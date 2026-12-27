"""Identificación compartida de contactos WA. Las discrepancias no enlazan operaciones."""
import re
from sqlalchemy import or_, func
from app.extensions import db
from app.models.client import Client
from app.models.prospecto import Prospecto
from app.models.wa_prospecto_base import WaProspectoBase
from app.services.meta_wa_config import normalize_phone_9d


def identificar(numero):
    num9 = normalize_phone_9d(numero)
    if not num9 or (str(numero).startswith('+') and not str(numero).startswith('+51')):
        return None, None, None
    formas = [num9, '51'+num9, '+51'+num9]
    wb = WaProspectoBase.query.filter_by(numero=num9).first()
    sheet_info = None
    if wb:
        sheet_info = dict(empresa=wb.empresa or '', rubro=wb.rubro or '', cargo=wb.cargo or '',
                          ruc=wb.ruc or '', email=wb.email or '', resultado=(wb.resultado or '').strip().upper())
    prospectos = Prospecto.query.filter(or_(*[col.in_(formas) for col in (
        Prospecto.telefono, Prospecto.telefono_alt, Prospecto.telefono_3,
        Prospecto.telefono_4, Prospecto.contacto_wa)])).all()
    prospecto_obj = prospectos[0] if len(prospectos)==1 else None
    documentos = {re.sub(r'[^0-9]', '', str(x.ruc)) for x in [wb, *prospectos] if x and x.ruc}
    documentos = {d for d in documentos if len(d) in (8,11)}
    telefonos = Client.phone
    if db.session.get_bind().dialect.name == 'postgresql':
        telefonos = func.regexp_replace(Client.phone, r'[^0-9;,]', '', 'g')
    candidatos = Client.query.filter(or_(telefonos.contains(num9),Client.dni.in_(documentos))).all()
    coincide = [c for c in candidatos if c.dni in documentos or any(
        normalize_phone_9d(t)==num9 for t in re.split('[;,]', c.phone or ''))]
    if (len(coincide)>1 or len(documentos)>1 or len(prospectos)>1 or
            (coincide and documentos and coincide[0].dni not in documentos)):
        return None, None, dict(tipo='requiere_revision', nota='Identidad ambigua. Verificar antes de vincular.')
    client = coincide[0] if coincide else None
    cliente_info = None
    # 4) Construir cliente_info
    if client:
        cliente_info = {
            'tipo':         'cliente',
            'nombre':       f"{client.nombres or ''} {client.apellido_paterno or ''}".strip(),
            'razon_social': client.razon_social or '',
            'doc':          client.dni,
            'doc_tipo':     client.document_type,
            'email':        client.email or '',
            'canal':        client.registration_canal or '',
            'kyc':          client.kyc_status or '',
            'sheet_resultado': sheet_info.get('resultado') if sheet_info else '',
            'en_sheet':     sheet_info is not None,
        }
    elif sheet_info and sheet_info.get('resultado') in ('CLIENTE',):
        # Sheet dice CLIENTE pero no encontramos registro en DB → requiere revisión
        cliente_info = {
            'tipo':         'requiere_revision',
            'razon_social': sheet_info.get('empresa', ''),
            'ruc':          sheet_info.get('ruc', ''),
            'email':        sheet_info.get('email', ''),
            'rubro':        sheet_info.get('rubro', ''),
            'nota':         'Sheet lo clasifica como CLIENTE pero no hay registro en la base de datos.',
            'en_sheet':     True,
        }
    elif prospecto_obj:
        cliente_info = {
            'tipo':         'prospecto',
            'nombre':       prospecto_obj.nombre_contacto or '',
            'razon_social': prospecto_obj.razon_social or '',
            'ruc':          prospecto_obj.ruc or '',
            'email':        prospecto_obj.email or '',
            'estado':       prospecto_obj.estado_comercial or '',
            'rubro':        prospecto_obj.rubro or '',
            'sheet_resultado': sheet_info.get('resultado') if sheet_info else '',
            'en_sheet':     sheet_info is not None,
        }
    elif sheet_info:
        # Solo en Sheet (no en Prospecto ni Client)
        resultado = sheet_info.get('resultado', '')
        cliente_info = {
            'tipo':         'sheet_only',
            'nombre':       wb.nombre or '',
            'razon_social': sheet_info.get('empresa', ''),
            'rubro':        sheet_info.get('rubro', ''),
            'email':        sheet_info.get('email', ''),
            'cargo':        sheet_info.get('cargo', ''),
            'ruc':          sheet_info.get('ruc', ''),
            'estado':       resultado,
            'en_sheet':     True,
        }

    return client, prospecto_obj, cliente_info
