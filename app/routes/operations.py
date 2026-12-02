"""
Rutas de Operaciones para QoriCash Trading V2
"""
from flask import Blueprint, render_template, request, jsonify, send_file
from flask_login import login_required, current_user
from app.services.operation_service import OperationService
from app.services.invoice_service import InvoiceService
from app.services.file_service import FileService
from app.services.notification_service import NotificationService
from app.services.compliance_service import ComplianceService
from app.utils.decorators import require_role
from app.extensions import csrf
from app.utils.formatters import now_peru
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from io import BytesIO
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

operations_bp = Blueprint('operations', __name__)

def _derive_bank_from_account(account_str: str) -> str:
    """
    Deriva el banco de QoriCash a partir del label/número de cuenta del cliente.
    En Perú se usan transferencias intrabancarias: banco cliente = banco QoriCash.
    """
    if not account_str:
        return ''
    u = account_str.upper()
    if 'BCP' in u or 'CREDITO' in u or 'CRÉDITO' in u:
        return 'BCP'
    if 'INTERBANK' in u or 'IBK' in u:
        return 'INTERBANK'
    if 'BANBIF' in u or 'BIF' in u:
        return 'BANBIF'
    if 'BBVA' in u or 'CONTINENTAL' in u:
        return 'BBVA'
    if 'SCOTIABANK' in u or 'SCOTIA' in u:
        return 'SCOTIABANK'
    return ''



def get_operator_name(operator_id):
    """
    Helper para obtener nombre de operador en templates

    Args:
        operator_id: ID del operador

    Returns:
        str: Nombre del operador o 'N/A'
    """
    if not operator_id:
        return 'N/A'

    from app.extensions import db
    from app.models.user import User
    operator = db.session.get(User, operator_id)
    return operator.username if operator else 'N/A'


# Registrar función helper en el contexto de templates
@operations_bp.app_template_filter('get_operator_name')
def get_operator_name_filter(operator_id):
    return get_operator_name(operator_id)


@operations_bp.route('/')
@operations_bp.route('/list')
@login_required
def operations_list():
    """
    Página de listado de operaciones

    Muestra solo las operaciones del día actual
    Filtrado:
    - Trader/App/Web: Solo ven operaciones de sus clientes del día
    - Master/Operador/Middle Office: Ven todas las operaciones del día
    """
    from app.models.operation import Operation
    from datetime import datetime
    from sqlalchemy import case

    if current_user.role in ['Trader', 'App', 'Web']:
        # Trader y Plataforma ven operaciones de SUS CLIENTES del día
        # (independientemente de quién creó la operación)
        from app.models.client import Client

        now = now_peru()
        start_of_day = datetime(now.year, now.month, now.day, 0, 0, 0)
        end_of_day = datetime(now.year, now.month, now.day, 23, 59, 59)

        # Ordenar con "En proceso" primero
        priority_order = case(
            (Operation.status == 'En proceso', 0),
            else_=1
        )

        # Filtrar operaciones donde el cliente pertenece al trader actual
        operations = Operation.query.join(Client).filter(
            Client.created_by == current_user.id,
            Operation.created_at >= start_of_day,
            Operation.created_at <= end_of_day
        ).order_by(
            priority_order,
            Operation.created_at.desc()
        ).all()
    else:
        # Otros roles (Master, Operador, Middle Office) ven todas las operaciones del día
        from app.models.user import User
        operations = OperationService.get_today_operations(exclude_user_id=User.get_demo_user_id())

    return render_template('operations/list.html',
                         user=current_user,
                         operations=operations,
                         get_operator_name=get_operator_name)


@operations_bp.route('/create')
@login_required
@require_role('Master', 'Trader', 'App', 'Web')
def create_page():
    """
    Página de creación de operación

    Los clientes se buscan dinámicamente desde el modal de búsqueda
    """
    return render_template('operations/create.html',
                         user=current_user)


@operations_bp.route('/history')
@login_required
def history():
    """
    Página de historial de operaciones

    Muestra todas las operaciones de todos los estados y fechas
    Disponible para todos los roles (Master, Trader, Operador, App, Web)

    Filtrado:
    - Trader/App/Web: Solo ve operaciones de sus clientes
    - Otros roles: Ven todas las operaciones
    """
    from app.models.operation import Operation
    from app.models.client import Client

    # Filtrar operaciones según el rol
    if current_user.role in ['Trader', 'App', 'Web']:
        # Trader/App/Web solo ven operaciones de sus clientes
        operations = Operation.query.join(Client).filter(
            Client.created_by == current_user.id
        ).order_by(Operation.created_at.desc()).all()
    else:
        # Otros roles ven todas las operaciones (excepto demo)
        from app.models.user import User
        operations = OperationService.get_all_operations(include_relations=False, exclude_user_id=User.get_demo_user_id())

    return render_template('operations/history.html',
                         user=current_user,
                         operations=operations)


def get_bank_account_info(operation, account_number):
    """
    Obtener información completa de una cuenta bancaria (Banco - Número)

    Args:
        operation: Objeto Operation
        account_number: Número de cuenta a buscar

    Returns:
        str: Formato "BANCO - NUMERO" o "-" si no existe
    """
    if not account_number or not operation.client:
        return '-'

    bank_accounts = operation.client.bank_accounts or []
    for account in bank_accounts:
        if account.get('account_number') == account_number:
            bank_name = account.get('bank_name', 'N/A')
            return f"{bank_name} - {account_number}"

    # Si no se encuentra en las cuentas del cliente, solo retornar el número
    return account_number


@operations_bp.route('/api/export_today')
@login_required
def export_today():
    """
    API: Exportar operaciones del día actual a Excel

    Las columnas varían según el rol:
    - Master y Operador: Incluyen columna de Usuario (email)
    - Trader: No incluye columna de Usuario
    """
    from app.models.user import User
    operations = OperationService.get_today_operations(exclude_user_id=User.get_demo_user_id())

    # Crear libro de Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Operaciones del Día"

    # Estilos
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    header_alignment = Alignment(horizontal="center", vertical="center")

    # Definir encabezados según el rol
    if current_user.role in ['Master', 'Presidente de Negocios', 'Operador']:
        headers = ['ID OP.', 'DOCUMENTO', 'CLIENTE', 'USD', 'T.C.', 'BASE', 'PIPS', 'PEN', 'CUENTA CARGO', 'CUENTA DESTINO', 'CANAL', 'ESTADO', 'FECHA', 'USUARIO']
    else:
        headers = ['ID OP.', 'DOCUMENTO', 'CLIENTE', 'USD', 'T.C.', 'BASE', 'PIPS', 'PEN', 'CUENTA CARGO', 'CUENTA DESTINO', 'CANAL', 'ESTADO', 'FECHA']

    # Escribir encabezados
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment

    # Escribir datos
    for row_num, op in enumerate(operations, 2):
        ws.cell(row=row_num, column=1, value=op.operation_id)
        ws.cell(row=row_num, column=2, value=op.client.dni if op.client else '-')
        ws.cell(row=row_num, column=3, value=op.client.full_name if op.client else '-')
        ws.cell(row=row_num, column=4, value=float(op.amount_usd))
        ws.cell(row=row_num, column=5, value=float(op.exchange_rate))
        ws.cell(row=row_num, column=6, value=float(op.base_rate) if op.base_rate else None)
        ws.cell(row=row_num, column=7, value=float(op.pips) if op.pips else None)
        ws.cell(row=row_num, column=8, value=float(op.amount_pen))
        ws.cell(row=row_num, column=9, value=get_bank_account_info(op, op.source_account))
        ws.cell(row=row_num, column=10, value=get_bank_account_info(op, op.destination_account))
        ws.cell(row=row_num, column=11, value='Web' if op.origen == 'plataforma' else 'Sistema')
        ws.cell(row=row_num, column=12, value=op.status)
        ws.cell(row=row_num, column=13, value=op.created_at.strftime('%d/%m/%Y %H:%M') if op.created_at else '-')

        # Solo agregar columna de usuario para Master y Operador
        if current_user.role in ['Master', 'Presidente de Negocios', 'Operador']:
            ws.cell(row=row_num, column=14, value=op.user.email if op.user else '-')

    # Ajustar ancho de columnas
    ws.column_dimensions['A'].width = 12
    ws.column_dimensions['B'].width = 15
    ws.column_dimensions['C'].width = 30
    ws.column_dimensions['D'].width = 12
    ws.column_dimensions['E'].width = 10
    ws.column_dimensions['F'].width = 10  # BASE
    ws.column_dimensions['G'].width = 10  # PIPS
    ws.column_dimensions['H'].width = 12
    ws.column_dimensions['I'].width = 35  # CUENTA CARGO (más ancho para banco + número)
    ws.column_dimensions['J'].width = 35  # CUENTA DESTINO (más ancho para banco + número)
    ws.column_dimensions['K'].width = 12  # CANAL
    ws.column_dimensions['L'].width = 15  # ESTADO
    ws.column_dimensions['M'].width = 18  # FECHA
    if current_user.role in ['Master', 'Presidente de Negocios', 'Operador']:
        ws.column_dimensions['N'].width = 30  # USUARIO

    # Guardar en memoria
    excel_file = BytesIO()
    wb.save(excel_file)
    excel_file.seek(0)

    # Nombre del archivo con fecha actual
    filename = f"operaciones_del_dia_{now_peru().strftime('%Y%m%d_%H%M%S')}.xlsx"

    return send_file(
        excel_file,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename
    )


@operations_bp.route('/api/export_history')
@login_required
def export_history():
    """
    API: Exportar historial de operaciones a Excel con filtro de fechas

    Query params opcionales:
        start_date: Fecha inicio (formato: YYYY-MM-DD)
        end_date: Fecha fin (formato: YYYY-MM-DD)

    Las columnas varían según el rol:
    - Master y Operador: Incluyen columna de Usuario (email)
    - Trader: No incluye columna de Usuario
    """
    from app.models.operation import Operation
    from datetime import datetime
    from app.utils.formatters import now_peru

    # Obtener parámetros de filtro de fechas
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    # Construir query base (excluir operaciones del usuario demo)
    from app.models.user import User
    demo_id = User.get_demo_user_id()
    query = Operation.query.filter(Operation.user_id != demo_id) if demo_id else Operation.query

    # Aplicar filtros de fecha si existen
    if start_date:
        try:
            start = datetime.strptime(start_date, '%Y-%m-%d')
            query = query.filter(Operation.created_at >= start)
        except ValueError:
            pass

    if end_date:
        try:
            # Agregar 23:59:59 al final del día
            end = datetime.strptime(end_date, '%Y-%m-%d')
            end = end.replace(hour=23, minute=59, second=59)
            query = query.filter(Operation.created_at <= end)
        except ValueError:
            pass

    # Ordenar por fecha descendente
    operations = query.order_by(Operation.created_at.desc()).all()

    # Crear libro de Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Historial de Operaciones"

    # Estilos
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    header_alignment = Alignment(horizontal="center", vertical="center")

    # Definir encabezados según el rol
    if current_user.role in ['Master', 'Presidente de Negocios', 'Operador']:
        headers = ['ID OP.', 'DOCUMENTO', 'CLIENTE', 'USD', 'T.C.', 'BASE', 'PIPS', 'PEN', 'CUENTA CARGO', 'CUENTA DESTINO', 'CANAL', 'ESTADO', 'FECHA', 'USUARIO']
    else:
        headers = ['ID OP.', 'DOCUMENTO', 'CLIENTE', 'USD', 'T.C.', 'BASE', 'PIPS', 'PEN', 'CUENTA CARGO', 'CUENTA DESTINO', 'CANAL', 'ESTADO', 'FECHA']

    # Escribir encabezados
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment

    # Escribir datos
    for row_num, op in enumerate(operations, 2):
        ws.cell(row=row_num, column=1, value=op.operation_id)
        ws.cell(row=row_num, column=2, value=op.client.dni if op.client else '-')
        ws.cell(row=row_num, column=3, value=op.client.full_name if op.client else '-')
        ws.cell(row=row_num, column=4, value=float(op.amount_usd))
        ws.cell(row=row_num, column=5, value=float(op.exchange_rate))
        ws.cell(row=row_num, column=6, value=float(op.base_rate) if op.base_rate else None)
        ws.cell(row=row_num, column=7, value=float(op.pips) if op.pips else None)
        ws.cell(row=row_num, column=8, value=float(op.amount_pen))
        ws.cell(row=row_num, column=9, value=get_bank_account_info(op, op.source_account))
        ws.cell(row=row_num, column=10, value=get_bank_account_info(op, op.destination_account))
        ws.cell(row=row_num, column=11, value='Web' if op.origen == 'plataforma' else 'Sistema')
        ws.cell(row=row_num, column=12, value=op.status)
        ws.cell(row=row_num, column=13, value=op.created_at.strftime('%d/%m/%Y %H:%M') if op.created_at else '-')

        # Solo agregar columna de usuario para Master y Operador
        if current_user.role in ['Master', 'Presidente de Negocios', 'Operador']:
            ws.cell(row=row_num, column=14, value=op.user.email if op.user else '-')

    # Ajustar ancho de columnas
    ws.column_dimensions['A'].width = 12
    ws.column_dimensions['B'].width = 15
    ws.column_dimensions['C'].width = 30
    ws.column_dimensions['D'].width = 12
    ws.column_dimensions['E'].width = 10
    ws.column_dimensions['F'].width = 10  # BASE
    ws.column_dimensions['G'].width = 10  # PIPS
    ws.column_dimensions['H'].width = 12
    ws.column_dimensions['I'].width = 35  # CUENTA CARGO (más ancho para banco + número)
    ws.column_dimensions['J'].width = 35  # CUENTA DESTINO (más ancho para banco + número)
    ws.column_dimensions['K'].width = 12  # CANAL
    ws.column_dimensions['L'].width = 15  # ESTADO
    ws.column_dimensions['M'].width = 18  # FECHA
    if current_user.role in ['Master', 'Presidente de Negocios', 'Operador']:
        ws.column_dimensions['N'].width = 30  # USUARIO

    # Guardar en memoria
    excel_file = BytesIO()
    wb.save(excel_file)
    excel_file.seek(0)

    # Nombre del archivo con fecha actual
    filename = f"historial_operaciones_{now_peru().strftime('%Y%m%d_%H%M%S')}.xlsx"

    return send_file(
        excel_file,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename
    )


@operations_bp.route('/api/list')
@login_required
def api_list():
    """
    API: Listar operaciones del día actual

    Query params:
        status: Filtrar por estado (opcional)
        client_id: Filtrar por cliente (opcional)
        all: Si es 'true', devuelve todas las operaciones (para historial)

    Filtrado por rol:
        - Trader/App/Web: Solo operaciones de sus clientes
        - Master/Operador/Middle Office: Todas las operaciones
    """
    status = request.args.get('status')
    client_id = request.args.get('client_id', type=int)
    show_all = request.args.get('all', 'false').lower() == 'true'

    from app.models.operation import Operation
    from app.models.client import Client
    from app.models.user import User
    from datetime import datetime
    from sqlalchemy import case

    demo_id = User.get_demo_user_id()

    if show_all:
        # Para el historial, mostrar todas las operaciones
        if status:
            operations = OperationService.get_operations_by_status(status, exclude_user_id=demo_id)
        elif client_id:
            operations = OperationService.get_operations_by_client(client_id)
        else:
            operations = OperationService.get_all_operations(include_relations=True, exclude_user_id=demo_id)
            # Filtrar según rol - por clientes del trader/app/web
            if current_user.role in ['Trader', 'App', 'Web']:
                trader_client_ids = [c.id for c in Client.query.filter_by(created_by=current_user.id).all()]
                operations = [op for op in operations if op.get('client_id') in trader_client_ids]
            return jsonify({'success': True, 'operations': operations})
    else:
        # Por defecto, solo operaciones del día actual
        if current_user.role in ['Trader', 'App', 'Web']:
            # Trader/App/Web ven operaciones de SUS CLIENTES del día
            now = now_peru()
            start_of_day = datetime(now.year, now.month, now.day, 0, 0, 0)
            end_of_day = datetime(now.year, now.month, now.day, 23, 59, 59)

            priority_order = case(
                (Operation.status == 'En proceso', 0),
                else_=1
            )

            query = Operation.query.join(Client).filter(
                Client.created_by == current_user.id,
                Operation.created_at >= start_of_day,
                Operation.created_at <= end_of_day
            )
            if demo_id:
                query = query.filter(Operation.user_id != demo_id)
            operations = query.order_by(
                priority_order,
                Operation.created_at.desc()
            ).all()
        else:
            # Otros roles (Master, Operador, Middle Office) ven todas las operaciones del día
            operations = OperationService.get_today_operations(exclude_user_id=demo_id)

        # get_today_operations devuelve objetos, necesitamos convertir a dict
        return jsonify({
            'success': True,
            'operations': [op.to_dict(include_relations=True) for op in operations]
        })


@operations_bp.route('/api/create', methods=['POST'])
@login_required
@require_role('Master', 'Trader', 'App', 'Web')
def create_operation():
    """
    API: Crear nueva operación

    POST JSON:
        client_id: int (required)
        operation_type: string (required) - 'Compra' o 'Venta'
        amount_usd: float (required)
        exchange_rate: float (required)
        source_account: string (optional)
        destination_account: string (optional)
        notes: string (optional)
    """
    data = request.get_json(silent=True) or {}

    if not data:
        return jsonify({'success': False, 'message': 'Cuerpo de la petición vacío o inválido'}), 400

    # Determinar origen según el rol del usuario
    if current_user.role == 'App':
        origen = 'app'
    elif current_user.role == 'Web':
        origen = 'web'
    else:
        origen = 'sistema'

    try:
        # Crear operación
        success, message, operation = OperationService.create_operation(
            current_user=current_user,
            client_id=data.get('client_id'),
            operation_type=data.get('operation_type'),
            amount_usd=data.get('amount_usd'),
            exchange_rate=data.get('exchange_rate'),
            source_account=data.get('source_account'),
            destination_account=data.get('destination_account'),
            notes=data.get('notes'),
            origen=origen,
            base_rate=data.get('base_rate')
        )

        if success:
            # Guardar depósitos y pagos iniciales si se proporcionaron
            try:
                from app.extensions import db as _db
                _changed = False
                if data.get('client_deposits') and isinstance(data['client_deposits'], list):
                    deps = data['client_deposits']
                    for dep in deps:
                        if not dep.get('qc_bank') and dep.get('cuenta_cargo'):
                            dep['qc_bank'] = _derive_bank_from_account(dep['cuenta_cargo'])
                    operation.client_deposits = deps
                    _changed = True
                if data.get('client_payments') and isinstance(data['client_payments'], list):
                    pays = data['client_payments']
                    for pay in pays:
                        if not pay.get('qc_bank') and pay.get('cuenta_destino'):
                            pay['qc_bank'] = _derive_bank_from_account(pay['cuenta_destino'])
                    operation.client_payments = pays
                    _changed = True
                if _changed:
                    _db.session.commit()
            except Exception as _e:
                logger.warning(f'No se pudieron guardar depósitos/pagos iniciales: {_e}')

            # Notificar creación
            NotificationService.notify_new_operation(operation)
            NotificationService.notify_dashboard_update()
            NotificationService.notify_position_update()

            # Enviar email automático
            try:
                from app.services.email_service import EmailService
                EmailService.send_new_operation_email(operation)
            except Exception as email_error:
                logger.warning(f'⚠️ No se pudo enviar email de nueva operación: {str(email_error)}')

            try:
                op_dict = operation.to_dict(include_relations=True)
            except Exception as dict_err:
                logger.error(f'Error serializando operación {operation.operation_id}: {dict_err}', exc_info=True)
                op_dict = {'id': operation.id, 'operation_id': operation.operation_id}

            return jsonify({
                'success': True,
                'message': message,
                'operation': op_dict
            }), 201
        else:
            return jsonify({
                'success': False,
                'message': message
            }), 400

    except Exception as e:
        import traceback
        logger.error(f'Error inesperado en create_operation: {e}\n{traceback.format_exc()}')
        from app.extensions import db as _db
        try:
            _db.session.rollback()
        except Exception:
            pass
        return jsonify({'success': False, 'message': f'Error interno: {str(e)}'}), 500


@operations_bp.route('/api/update_status/<int:operation_id>', methods=['PATCH'])
@login_required
@require_role('Master', 'Operador', 'Middle Office')
def update_status(operation_id):
    """
    API: Actualizar estado de operación
    
    PATCH JSON:
        status: string (required) - 'Pendiente', 'En proceso', 'Completada', 'Cancelado'
        notes: string (optional)
    """
    data = request.get_json()
    new_status = data.get('status')
    notes = data.get('notes')
    
    if not new_status:
        return jsonify({
            'success': False,
            'message': 'El estado es requerido'
        }), 400
    
    # Obtener operación para guardar estado anterior
    operation = OperationService.get_operation_by_id(operation_id)
    old_status = operation.status if operation else None
    
    # Actualizar estado
    success, message, operation = OperationService.update_operation_status(
        current_user=current_user,
        operation_id=operation_id,
        new_status=new_status,
        notes=notes
    )
    
    if success:
        # Notificar según el nuevo estado
        NotificationService.notify_operation_updated(operation, old_status)

        if new_status == 'Completada':
            NotificationService.notify_operation_completed(operation)
            # Recalcular perfil de riesgo automáticamente al completar la operación
            try:
                ComplianceService.update_client_risk_profile(
                    operation.client_id,
                    user_id=None,
                    auto_commit=True
                )
            except Exception as e:
                logger.warning(f'[Risk] No se pudo recalcular perfil cliente {operation.client_id}: {e}')

        NotificationService.notify_dashboard_update()
        NotificationService.notify_position_update()
        
        return jsonify({
            'success': True,
            'message': message,
            'operation': operation.to_dict(include_relations=True)
        })
    else:
        return jsonify({
            'success': False,
            'message': message
        }), 400


@operations_bp.route('/api/upload_proof/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master', 'Operador', 'Middle Office')
def upload_proof(operation_id):
    """
    API: Subir comprobantes de operación
    
    Form data:
        payment_proof: file (optional)
        operator_proof: file (optional)
    """
    operation = OperationService.get_operation_by_id(operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404
    
    file_service = FileService()
    
    payment_proof_url = None
    operator_proof_url = None
    
    # Subir comprobante de pago (cliente)
    if 'payment_proof' in request.files:
        file = request.files['payment_proof']
        success, message, url = file_service.upload_payment_proof(file, operation.operation_id)
        if success:
            payment_proof_url = url
        else:
            return jsonify({'success': False, 'message': f'Error comprobante de pago: {message}'}), 400
    
    # Subir comprobante del operador
    if 'operator_proof' in request.files:
        file = request.files['operator_proof']
        success, message, url = file_service.upload_operator_proof(file, operation.operation_id)
        if success:
            operator_proof_url = url
        else:
            return jsonify({'success': False, 'message': f'Error comprobante del operador: {message}'}), 400
    
    # Actualizar operación con URLs
    if payment_proof_url or operator_proof_url:
        success, message, operation = OperationService.update_operation_proofs(
            current_user=current_user,
            operation_id=operation_id,
            payment_proof_url=payment_proof_url,
            operator_proof_url=operator_proof_url
        )
        
        if success:
            # Notificar si se subió comprobante de pago del cliente (operación pasa a En proceso)
            if payment_proof_url and operation.status == 'En proceso':
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService.notify_operation_in_process(operation)
                except Exception as ne:
                    current_app.logger.warning(f'[upload_proof] notify_in_process error: {ne}')
            return jsonify({
                'success': True,
                'message': message,
                'operation': operation.to_dict(include_relations=True)
            })
        else:
            return jsonify({'success': False, 'message': message}), 400

    return jsonify({'success': False, 'message': 'No se seleccionó ningún archivo'}), 400


@operations_bp.route('/api/cancel/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master', 'Trader', 'App', 'Web')
def cancel_operation(operation_id):
    """
    API: Cancelar operación
    
    POST JSON:
        reason: string (required)
    """
    data = request.get_json()
    reason = data.get('reason', '').strip()
    
    if not reason:
        return jsonify({
            'success': False,
            'message': 'La razón de cancelación es requerida'
        }), 400
    
    # Cancelar operación
    success, message, operation = OperationService.cancel_operation(
        current_user=current_user,
        operation_id=operation_id,
        reason=reason
    )
    
    if success:
        # Notificar cancelación
        NotificationService.notify_operation_canceled(operation, reason)
        NotificationService.notify_dashboard_update()
        NotificationService.notify_position_update()

        # Notificar al cliente móvil en tiempo real si es operación de canal app
        if operation.client:
            NotificationService.notify_operation_canceled_to_mobile_client(operation, reason)

        # Enviar correo de cancelación
        try:
            from app.services.email_service import EmailService
            EmailService.send_canceled_operation_email(operation, reason)
        except Exception as e:
            logger.warning(f'Error al enviar email de operación cancelada: {str(e)}')

        # Notificar al cliente vía WhatsApp
        try:
            from app.services.wa_bot import wa_notify_operacion_cancelada
            titular = operation.client.full_name if operation.client else operation.operation_id
            wa_notify_operacion_cancelada(operation.client, operation.operation_id, titular, reason)
        except Exception as e_wa:
            logger.warning(f'Error al enviar WA de cancelación para {operation.operation_id}: {e_wa}')

        return jsonify({
            'success': True,
            'message': message,
            'operation': operation.to_dict(include_relations=True)
        })
    else:
        return jsonify({
            'success': False,
            'message': message
        }), 400


@operations_bp.route('/api/cancel-app-override/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master', 'Trader', 'App', 'Web')
def cancel_app_operation_override(operation_id):
    """
    Cancelar desde el panel web una operación de canal 'app' que está 'En proceso'.
    Excepción especial: normalmente solo se pueden cancelar operaciones 'Pendiente'.
    El motivo se envía al cliente en tiempo real vía Socket.IO.
    """
    data   = request.get_json()
    reason = (data.get('reason') or '').strip()

    if not reason:
        return jsonify({'success': False, 'message': 'La razón de cancelación es requerida'}), 400

    success, message, operation = OperationService.cancel_operation(
        current_user=current_user,
        operation_id=operation_id,
        reason=reason,
        force_app_override=True,
    )

    if not success:
        return jsonify({'success': False, 'message': message}), 400

    # Notificar al cliente móvil en tiempo real
    NotificationService.notify_operation_canceled_to_mobile_client(operation, reason)

    # Notificaciones estándar al equipo
    NotificationService.notify_operation_canceled(operation, reason)
    NotificationService.notify_dashboard_update()
    NotificationService.notify_position_update()

    # Correo de cancelación
    try:
        from app.services.email_service import EmailService
        EmailService.send_canceled_operation_email(operation, reason)
    except Exception as e:
        logger.warning(f'Error al enviar email de cancelación app-override: {e}')

    # WhatsApp
    try:
        from app.services.wa_bot import wa_notify_operacion_cancelada
        titular = operation.client.full_name if operation.client else operation.operation_id
        wa_notify_operacion_cancelada(operation.client, operation.operation_id, titular, reason)
    except Exception as e_wa:
        logger.warning(f'Error WA cancel app-override {operation.operation_id}: {e_wa}')

    return jsonify({
        'success': True,
        'message': message,
        'operation': operation.to_dict(include_relations=True),
    })


@operations_bp.route('/api/<string:operation_id>')
@login_required
def get_operation(operation_id):
    """
    API: Obtener detalles de una operación
    
    Args:
        operation_id: Puede ser ID numérico o operation_id (EXP-XXXX)
    """
    # Intentar como ID numérico
    try:
        op_id = int(operation_id)
        operation = OperationService.get_operation_by_id(op_id)
    except ValueError:
        # Buscar por operation_id string
        operation = OperationService.get_operation_by_operation_id(operation_id)
    
    if not operation:
        return jsonify({
            'success': False,
            'message': 'Operación no encontrada'
        }), 404

    # Validar permisos: Master y Operador ven todas, otros solo las propias
    if current_user.role not in ['Master', 'Operador']:
        if operation.user_id != current_user.id:
            return jsonify({
                'success': False,
                'message': 'No tienes permiso para ver esta operación'
            }), 403

    return jsonify({
        'success': True,
        'operation': operation.to_dict(include_relations=True)
    })


@operations_bp.route('/api/badge_count')
@login_required
@require_role('Master', 'Operador')
def ops_badge_count():
    """Badge: cantidad de operaciones Pendientes."""
    from app.models.operation import Operation
    count = Operation.query.filter_by(status='Pendiente').count()
    return jsonify({'count': count})


@operations_bp.route('/api/today')
@login_required
def get_today_operations():
    """
    API: Obtener operaciones de hoy
    """
    from app.models.user import User
    operations = OperationService.get_today_operations(exclude_user_id=User.get_demo_user_id())
    return jsonify({
        'success': True,
        'operations': [op.to_dict(include_relations=True) for op in operations]
    })


@operations_bp.route('/api/for_operator')
@login_required
@require_role('Operador')
def get_for_operator():
    """
    API: Obtener operaciones para operador (Pendientes y En proceso)
    """
    from app.models.user import User
    operations = OperationService.get_operations_for_operator(exclude_user_id=User.get_demo_user_id())
    return jsonify({
        'success': True,
        'operations': [op.to_dict(include_relations=True) for op in operations]
    })


# === NUEVOS ENDPOINTS ===

@operations_bp.route('/api/update/<int:operation_id>', methods=['PUT', 'PATCH'])
@login_required
@require_role('Master', 'Trader')
def update_operation(operation_id):
    """
    API: Actualizar operación (monto, abonos, pagos)

    Solo Trader puede editar en estado Pendiente
    Master puede editar siempre

    PUT/PATCH JSON:
        amount_usd: float (optional) - Solo editable
        client_deposits: array (optional) - Abonos del cliente
        client_payments: array (optional) - Pagos al cliente
    """
    from app.extensions import db
    from app.models.operation import Operation
    from app.models.audit_log import AuditLog

    data = request.get_json()
    operation = db.session.get(Operation, operation_id)

    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    # Validar permisos
    if current_user.role == 'Trader':
        if not operation.can_trader_edit():
            return jsonify({'success': False, 'message': 'No puedes editar esta operación en estado: ' + operation.status}), 403
    elif current_user.role == 'Operador':
        # Operador solo puede ver, no editar (excepto al finalizar)
        return jsonify({'success': False, 'message': 'Los operadores no pueden editar operaciones'}), 403
    # Master puede editar siempre

    try:
        # Actualizar tipo de operación (solo Master)
        if 'operation_type' in data:
            if current_user.role != 'Master':
                return jsonify({'success': False, 'message': 'Solo Master puede cambiar el tipo de operación'}), 403
            new_type = data['operation_type']
            if new_type not in ('Compra', 'Venta'):
                return jsonify({'success': False, 'message': 'operation_type debe ser Compra o Venta'}), 400
            old_type = operation.operation_type
            if old_type != new_type:
                operation.operation_type = new_type
                AuditLog.log_action(
                    user_id=current_user.id,
                    action='UPDATE_OPERATION',
                    entity='Operation',
                    entity_id=operation.id,
                    details=f'Tipo cambiado de {old_type} a {new_type}'
                )

        # Actualizar monto USD si se proporciona
        amount_modified = False
        old_amount_usd_for_email = None
        old_amount_pen_for_email = None

        if 'amount_usd' in data:
            new_amount = float(data['amount_usd'])
            if new_amount <= 0:
                return jsonify({'success': False, 'message': 'El monto debe ser mayor a 0'}), 400


            # Registrar log de modificación
            old_amount = float(operation.amount_usd)
            if old_amount != new_amount:
                # Guardar valores anteriores para el correo
                old_amount_usd_for_email = old_amount
                old_amount_pen_for_email = float(operation.amount_pen)
                amount_modified = True

                operation.add_modification_log(
                    user=current_user,
                    campo='amount_usd',
                    valor_anterior=old_amount,
                    valor_nuevo=new_amount
                )

                operation.amount_usd = new_amount
                # Recalcular monto en PEN
                operation.amount_pen = new_amount * float(operation.exchange_rate)

                # Registrar en auditoría
                AuditLog.log_action(
                    user_id=current_user.id,
                    action='UPDATE_OPERATION',
                    entity='Operation',
                    entity_id=operation.id,
                    details=f'Monto modificado de ${old_amount} a ${new_amount}'
                )

        # Actualizar abonos del cliente
        if 'client_deposits' in data:
            new_deposits = data['client_deposits']
            if not isinstance(new_deposits, list):
                return jsonify({'success': False, 'message': 'client_deposits debe ser un array'}), 400

            # Preservar comprobante_url existente si el frontend no envía uno
            existing_deposits = operation.client_deposits or []
            for i, dep in enumerate(new_deposits):
                if i < len(existing_deposits) and existing_deposits[i].get('comprobante_url'):
                    if not dep.get('comprobante_url'):
                        dep['comprobante_url'] = existing_deposits[i]['comprobante_url']
                # Fallback: derivar qc_bank del banco de la cuenta cargo si no viene del frontend
                if not dep.get('qc_bank') and dep.get('cuenta_cargo'):
                    dep['qc_bank'] = _derive_bank_from_account(dep['cuenta_cargo'])

            operation.client_deposits = new_deposits

        # Actualizar pagos al cliente
        if 'client_payments' in data:
            payments = data['client_payments']
            if not isinstance(payments, list):
                return jsonify({'success': False, 'message': 'client_payments debe ser un array'}), 400
            if len(payments) > 4:
                return jsonify({'success': False, 'message': 'Máximo 4 pagos permitidos'}), 400
            # Fallback: derivar qc_bank del banco de la cuenta destino del cliente
            for pay in payments:
                if not pay.get('qc_bank') and pay.get('cuenta_destino'):
                    pay['qc_bank'] = _derive_bank_from_account(pay['cuenta_destino'])
            operation.client_payments = payments

        # Actualizar base_rate (tasa base para cálculo de utilidad del trader)
        if 'base_rate' in data:
            new_base = data['base_rate']
            if new_base is not None:
                base_f = float(new_base)
                tc_f   = float(operation.exchange_rate)
                operation.base_rate = base_f
                if operation.operation_type == 'Compra':
                    operation.pips = round((base_f - tc_f) * 10000, 1)
                else:
                    operation.pips = round((tc_f - base_f) * 10000, 1)
            else:
                operation.base_rate = None
                operation.pips = None

        db.session.commit()

        # Enviar correo si se modificó el monto
        if amount_modified and old_amount_usd_for_email is not None:
            try:
                from app.services.email_service import EmailService
                EmailService.send_amount_modified_operation_email(
                    operation,
                    old_amount_usd_for_email,
                    old_amount_pen_for_email
                )
            except Exception as e:
                # No bloquear por errores de email
                import logging
                logging.warning(f'Error al enviar email de modificación de monto: {str(e)}')

        # Notificar en tiempo real la operación actualizada (admin → operadores/traders)
        try:
            NotificationService.notify_operation_updated(operation, old_status=operation.estado)
        except Exception as _e:
            import logging as _log
            _log.warning(f'Error emitiendo Socket.IO operacion_actualizada {operation.id}: {_e}')

        # Notificar actualización de posición
        NotificationService.notify_position_update()

        return jsonify({
            'success': True,
            'message': 'Operación actualizada correctamente',
            'operation': operation.to_dict(include_relations=True)
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error al actualizar: {str(e)}'}), 500


@operations_bp.route('/api/send_to_process/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master', 'Trader', 'App', 'Web')
def send_to_process(operation_id):
    """
    API: Enviar operación a proceso (Trader)

    Valida que:
    - Suma de abonos coincida con el total
    - Suma de pagos coincida con el total
    - La operación esté en estado Pendiente

    Cambia estado a 'En proceso'
    """
    from app.extensions import db
    from app.models.operation import Operation
    from app.models.audit_log import AuditLog

    operation = db.session.get(Operation, operation_id)

    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    if operation.status != 'Pendiente':
        return jsonify({'success': False, 'message': 'Solo se pueden enviar a proceso operaciones Pendientes'}), 400

    # Validar suma de abonos
    if not operation.validate_deposits_sum():
        if operation.operation_type == 'Compra':
            expected = float(operation.amount_usd)
            currency = 'USD'
        else:
            expected = float(operation.amount_pen)
            currency = 'PEN'
        return jsonify({
            'success': False,
            'message': f'La suma de abonos ({operation.get_total_deposits():.2f}) no coincide con el total de la operación ({expected:.2f} {currency})'
        }), 400

    # Validar suma de pagos
    if not operation.validate_payments_sum():
        if operation.operation_type == 'Venta':
            expected = float(operation.amount_usd)
            currency = 'USD'
        else:
            expected = float(operation.amount_pen)
            currency = 'PEN'
        return jsonify({
            'success': False,
            'message': f'La suma de pagos ({operation.get_total_payments():.2f}) no coincide con el total de la operación ({expected:.2f} {currency})'
        }), 400

    try:
        operation.status = 'En proceso'
        operation.in_process_since = now_peru()  # Registrar cuándo entró en proceso

        # Asignar operador automáticamente de forma balanceada
        assigned_operator_id = OperationService.assign_operator_balanced()
        if assigned_operator_id:
            operation.assigned_operator_id = assigned_operator_id
            logger.info(f"Operación {operation.operation_id} asignada al operador ID: {assigned_operator_id}")
        else:
            logger.warning(f"No se pudo asignar operador a {operation.operation_id}")

        AuditLog.log_action(
            user_id=current_user.id,
            action='UPDATE_OPERATION',
            entity='Operation',
            entity_id=operation.id,
            details=f'Operación {operation.operation_id} enviada a proceso' +
                   (f' y asignada al operador ID {assigned_operator_id}' if assigned_operator_id else '')
        )

        db.session.commit()

        # Notificar actualización general
        NotificationService.notify_operation_updated(operation, 'Pendiente')
        NotificationService.notify_dashboard_update()

        # Notificar al operador asignado
        if assigned_operator_id:
            from app.models.user import User
            assigned_operator = db.session.get(User, assigned_operator_id)
            if assigned_operator:
                NotificationService.notify_operation_assigned(operation, assigned_operator)

        return jsonify({
            'success': True,
            'message': 'Operación enviada a proceso correctamente',
            'operation': operation.to_dict(include_relations=True)
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500


@operations_bp.route('/api/return_to_pending/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Operador', 'Master')
def return_to_pending(operation_id):
    """
    API: Devolver operación a pendiente (Operador o Master)

    Solo disponible cuando el estado es 'En proceso'
    Devuelve al trader la capacidad de editar
    """
    from app.extensions import db
    from app.models.operation import Operation
    from app.models.audit_log import AuditLog

    data = request.get_json() or {}
    reason = data.get('reason', '').strip()

    operation = db.session.get(Operation, operation_id)

    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    if operation.status != 'En proceso':
        return jsonify({'success': False, 'message': 'Solo se pueden devolver operaciones en proceso'}), 400

    # Verificar que el operador esté asignado a esta operación (Master puede editar todas)
    if current_user.role == 'Operador':
        if not operation.is_assigned_to_operator(current_user.id):
            return jsonify({
                'success': False,
                'message': 'Esta operación está asignada a otro operador. Solo puedes editar operaciones asignadas a ti.'
            }), 403

    try:
        operation.status = 'Pendiente'
        operation.in_process_since = None  # Limpiar timestamp al devolver a pendiente
        operation.assigned_operator_id = None  # Limpiar asignación de operador

        # Agregar nota con razón de devolución
        if reason:
            from app.utils.formatters import now_peru
            user_label = getattr(current_user, 'full_name', None) or getattr(current_user, 'username', 'Sistema')
            devuelto_entry = f"[{now_peru().strftime('%Y-%m-%d %H:%M')} | {user_label}] [DEVUELTO] {reason}"
            operation.notes = (operation.notes or '') + f'\n\n{devuelto_entry}'

        AuditLog.log_action(
            user_id=current_user.id,
            action='UPDATE_OPERATION',
            entity='Operation',
            entity_id=operation.id,
            details=f'Operación {operation.operation_id} devuelta a pendiente. Razón: {reason or "No especificada"}'
        )

        db.session.commit()

        # Notificar
        NotificationService.notify_operation_updated(operation, 'En proceso')
        NotificationService.notify_dashboard_update()

        return jsonify({
            'success': True,
            'message': 'Operación devuelta a pendiente correctamente',
            'operation': operation.to_dict(include_relations=True)
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500


@operations_bp.route('/api/complete/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Operador', 'Master')
def complete_operation(operation_id):
    """
    API: Finalizar operación (Operador o Master)

    POST JSON:
        operator_proofs: array (optional) - Comprobantes del operador
        operator_comments: string (optional) - Comentarios

    Cambia estado a 'Completada'
    """
    from app.extensions import db
    from app.models.operation import Operation
    from app.models.audit_log import AuditLog
    from datetime import datetime
    import logging

    logger = logging.getLogger(__name__)
    logger.info(f'[COMPLETE-ENDPOINT] Iniciando completar operación ID={operation_id}')

    data = request.get_json() or {}
    logger.info(f'[COMPLETE-ENDPOINT] Data recibida: {data}')

    operation = db.session.get(Operation, operation_id)

    if not operation:
        logger.warning(f'[COMPLETE-ENDPOINT] Operación {operation_id} no encontrada')
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    logger.info(f'[COMPLETE-ENDPOINT] Estado actual de operación: {operation.status}')
    if operation.status != 'En proceso':
        logger.warning(f'[COMPLETE-ENDPOINT] Intento de completar operación con estado {operation.status}')
        return jsonify({'success': False, 'message': f'Solo se pueden completar operaciones en proceso. Estado actual: {operation.status}'}), 400

    # Verificar que el operador esté asignado a esta operación (Master puede editar todas)
    if current_user.role == 'Operador':
        if not operation.is_assigned_to_operator(current_user.id):
            return jsonify({
                'success': False,
                'message': 'Esta operación está asignada a otro operador. Solo puedes editar operaciones asignadas a ti.'
            }), 403

    # Guardar el ID como int antes de cualquier rollback para acceso seguro post-commit
    operation_db_id = operation.id
    operation_code = operation.operation_id

    try:
        # Guardar comprobantes del operador
        if 'operator_proofs' in data:
            proofs = data['operator_proofs']
            if len(proofs) > 4:
                return jsonify({'success': False, 'message': 'Máximo 4 comprobantes permitidos'}), 400
            operation.operator_proofs = proofs

        # Guardar comentarios
        if 'operator_comments' in data:
            operation.operator_comments = data['operator_comments']

        # Validar que existen comprobantes del operador (guardia backend — la UI ya lo verifica)
        effective_proofs = operation.operator_proofs or []
        if not effective_proofs:
            return jsonify({'success': False, 'message': 'Debes subir al menos un comprobante antes de finalizar la operación'}), 400

        # Si no tiene operador asignado, asignar el usuario actual que está completando
        if not operation.assigned_operator_id:
            operation.assigned_operator_id = current_user.id

        operation.status = 'Completada'
        operation.completed_at = now_peru()
        operation.in_process_since = None  # Limpiar timestamp al completar
        # NO limpiar assigned_operator_id - necesitamos mantener quién atendió la operación

        AuditLog.log_action(
            user_id=current_user.id,
            action='COMPLETE_OPERATION',
            entity='Operation',
            entity_id=operation_db_id,
            details=f'Operación {operation_code} completada'
        )

        db.session.commit()

        # CONTABILIDAD: Asiento automático al completar — completamente aislado
        try:
            from app.services.accounting.journal_service import JournalService
            JournalService.create_entry_for_completed_operation(
                operation,
                created_by_id=current_user.id,
            )
        except Exception as e:
            logger.error(
                f'[Accounting] Error al registrar asiento contable '
                f'para {operation_code}: {str(e)}'
            )
            try:
                db.session.rollback()
            except Exception:
                pass

        # SALDOS BANCARIOS: Actualizar balance automáticamente al completar
        try:
            from app.models.bank_balance import BankBalance
            BankBalance.apply_operation(operation)
        except Exception as e:
            logger.error(f'[BankBalance] Error en auto-update para {operation_code}: {str(e)}')
        finally:
            # Limpiar sesión siempre antes de continuar con factura y email
            try:
                db.session.rollback()
            except Exception:
                pass

        # Validación post-completado: detectar si apply_operation falló silenciosamente
        try:
            from app.models.bank_movement import BankMovement as _BM
            _mv_count = _BM.query.filter_by(
                source_type='operation', operation_id=operation_db_id
            ).count()
            if _mv_count == 0:
                logger.error(
                    f'[Treasury] ALERTA: {operation_code} completada sin BankMovements. '
                    f'Posible constraint activo en bank_balances o banco no determinable.'
                )
            else:
                logger.info(f'[Treasury] OK: {operation_code} → {_mv_count} movimiento(s) en ledger.')
        except Exception as _ve:
            logger.warning(f'[Treasury] No se pudo validar movimientos para {operation_code}: {_ve}')

        # Otorgar beneficio de referido si aplica
        try:
            from app.services.referral_service import referral_service
            referral_service.grant_referral_benefit(operation)
        except Exception as e:
            logger.warning(f"⚠️ Error al otorgar beneficio de referido: {str(e)}")
            try:
                db.session.rollback()
            except Exception:
                pass

        # Consumir código de recompensa (pips) si la operación lo tiene
        try:
            if operation.coupon_code:
                from app.models.client import Client as ClientModel
                from app.services.referral_service import referral_service
                op_client = db.session.get(ClientModel, operation.client_id)
                if op_client:
                    referral_service.consume_reward_code(
                        operation.coupon_code, operation.id, op_client
                    )
        except Exception as e:
            logger.warning(f"⚠️ Error al consumir reward code: {str(e)}")

        # Generar factura electrónica
        invoice_generated = False
        try:
            from app.services.invoice_service import InvoiceService

            logger.info(f'[OPERATION-{operation_code}] ========== INICIANDO PROCESO DE FACTURACIÓN ==========')

            if InvoiceService.is_enabled():
                logger.info(f'[OPERATION-{operation_code}] Facturacion electronica HABILITADA — generando...')

                success_invoice, message_invoice, invoice = InvoiceService.generate_invoice_for_operation(operation_db_id)

                if success_invoice and invoice:
                    logger.info(f'[OPERATION-{operation_code}] Factura generada: {invoice.invoice_number}')
                    invoice_generated = True
                else:
                    logger.error(f'[OPERATION-{operation_code}] ERROR al generar factura: {message_invoice}')
            else:
                logger.warning(f'[OPERATION-{operation_code}] Facturacion electronica DESHABILITADA en configuracion')

            logger.info(f'[OPERATION-{operation_code}] ========== FIN PROCESO DE FACTURACIÓN ==========')

        except Exception as e:
            logger.error(f'[OPERATION-{operation_code}] Excepcion al generar factura: {str(e)}')
            logger.exception(e)

        # Recargar operación fresca desde DB para email/notificaciones
        # (evita acceso a atributos sobre objeto expirado tras múltiples rollbacks)
        try:
            fresh_op = db.session.get(Operation, operation_db_id)
        except Exception:
            fresh_op = operation

        # Enviar email de confirmación
        try:
            logger.info(f'[COMPLETE] Enviando email para {operation_code}...')
            from app.services.email_service import EmailService
            success, message = EmailService.send_completed_operation_email(fresh_op or operation)
            if success:
                logger.info(f'[COMPLETE] Email enviado para {operation_code}')
            else:
                logger.warning(f'[COMPLETE] Error email para {operation_code}: {message}')
        except Exception as e:
            logger.error(f'[COMPLETE] Excepcion email para {operation_code}: {str(e)}')
            logger.exception(e)

        # Notificar vía WhatsApp al cliente usando plantilla aprobada por Meta
        # (funciona aunque el cliente no haya escrito al bot previamente)
        try:
            from app.services.wa_bot import wa_notify_operacion_completada
            _op_ref = fresh_op or operation
            _client = getattr(_op_ref, 'client', None)
            logger.warning(f'[COMPLETE-WA] {operation_code}: client={_client!r}')
            _titular = _client.full_name or _client.razon_social if _client else _op_ref.operation_id
            _email_raw = (getattr(_client, 'email', '') or '')
            _emails = [e.strip() for e in _email_raw.split(';') if e.strip() and '@' in e]
            _email_txt = _emails[0] if _emails else 'correo registrado'
            wa_notify_operacion_completada(_client, _op_ref.operation_id, _titular, _email_txt)
            logger.warning(f'[COMPLETE-WA] {operation_code}: wa_notify_operacion_completada llamado OK')
        except Exception as e_wa:
            logger.warning(f'[COMPLETE-WA] {operation_code}: excepcion en bloque WA: {e_wa}')

        # Notificar
        try:
            NotificationService.notify_operation_completed(fresh_op or operation)
        except Exception as e_notif:
            logger.warning(f'[COMPLETE] Error notificacion completada {operation_code}: {e_notif}')
        try:
            NotificationService.notify_dashboard_update()
        except Exception as e_dash:
            logger.warning(f'[COMPLETE] Error notificacion dashboard {operation_code}: {e_dash}')

        # Recalcular score de riesgo del cliente automáticamente
        try:
            client_id = (fresh_op or operation).client_id
            ComplianceService.update_client_risk_profile(
                client_id,
                user_id=None,
                auto_commit=True
            )
        except Exception as e_risk:
            logger.warning(f'[COMPLETE] No se pudo actualizar score de riesgo: {e_risk}')
            try:
                db.session.rollback()
            except Exception:
                pass

        # Limpiar sesión antes del to_dict para evitar transacción abortada
        try:
            db.session.rollback()
        except Exception:
            pass

        try:
            op_dict = (fresh_op or operation).to_dict(include_relations=True)
        except Exception as e_dict:
            logger.error(f'[COMPLETE] Error en to_dict para {operation_code}: {e_dict}')
            op_dict = {'id': operation_db_id, 'operation_id': operation_code, 'status': 'completado'}

        return jsonify({
            'success': True,
            'message': 'Operación completada exitosamente',
            'operation': op_dict
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500


@operations_bp.route('/api/upload_deposit_proof/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master', 'Trader', 'App', 'Web')
def upload_deposit_proof(operation_id):
    """
    API: Subir comprobante de abono del cliente

    Form data:
        file: archivo
        deposit_index: índice del abono a actualizar
    """
    from app.extensions import db
    from app.models.operation import Operation

    logger.debug(f"upload_deposit_proof llamado para operación {operation_id}")

    operation = db.session.get(Operation, operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No se envió ningún archivo'}), 400

    deposit_index = request.form.get('deposit_index', type=int)
    if deposit_index is None:
        return jsonify({'success': False, 'message': 'deposit_index es requerido'}), 400

    file = request.files['file']

    file_service = FileService()

    success, message, url = file_service.upload_file(
        file,
        'deposits',
        f"{operation.operation_id}_deposit_{deposit_index}"
    )

    logger.debug(f"upload_deposit_proof resultado: success={success}")

    if not success:
        return jsonify({'success': False, 'message': message}), 400

    # Actualizar el abono con la URL del comprobante
    deposits = operation.client_deposits
    # Asegurar que existe el índice (crear entradas vacías si es necesario)
    while len(deposits) <= deposit_index:
        deposits.append({})
    deposits[deposit_index]['comprobante_url'] = url
    operation.client_deposits = deposits
    db.session.commit()

    try:
        from app.services.notification_service import NotificationService
        NotificationService.notify_deposit_proof_uploaded(operation, current_user)
    except Exception as ne:
        current_app.logger.warning(f'[upload_deposit_proof] notify error: {ne}')

    return jsonify({
        'success': True,
        'message': 'Comprobante subido correctamente',
        'url': url
    })


@operations_bp.route('/api/upload_operator_proof/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Operador', 'Master')
def upload_operator_proof_new(operation_id):
    """
    API: Subir comprobante del operador

    Form data:
        file: archivo
        proof_index: índice del comprobante
        comentario: string (optional)
    """
    from app.extensions import db
    from app.models.operation import Operation

    operation = db.session.get(Operation, operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    if operation.status != 'En proceso':
        return jsonify({'success': False, 'message': 'Solo se pueden subir comprobantes en operaciones en proceso'}), 400

    if 'file' not in request.files:
        return jsonify({'success': False, 'message': 'No se envió ningún archivo'}), 400

    file = request.files['file']
    proof_index = request.form.get('proof_index', type=int, default=0)
    comentario = request.form.get('comentario', '')

    file_service = FileService()

    success, message, url = file_service.upload_file(
        file,
        'operator_proofs',
        f"{operation.operation_id}_proof_{proof_index}"
    )

    if not success:
        return jsonify({'success': False, 'message': message}), 400

    # Agregar comprobante a la lista
    proofs = operation.operator_proofs
    if len(proofs) >= 4:
        return jsonify({'success': False, 'message': 'Máximo 4 comprobantes permitidos'}), 400

    proofs.append({
        'comprobante_url': url,
        'comentario': comentario
    })
    operation.operator_proofs = proofs
    db.session.commit()

    try:
        from app.services.notification_service import NotificationService
        NotificationService.notify_operator_proof_uploaded(operation, current_user)
    except Exception as ne:
        current_app.logger.warning(f'[upload_operator_proof] notify error: {ne}')

    return jsonify({
        'success': True,
        'message': 'Comprobante subido correctamente',
        'url': url,
        'proofs': operation.operator_proofs
    })


@operations_bp.route('/api/delete_operator_proof/<int:operation_id>/<int:proof_id>', methods=['DELETE'])
@login_required
@require_role('Operador', 'Master')
def delete_operator_proof(operation_id, proof_id):
    """
    API: Eliminar comprobante del operador

    DELETE: Elimina un comprobante específico del operador
    """
    from app.extensions import db
    from app.models.operation import Operation

    operation = db.session.get(Operation, operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    if operation.status != 'En proceso':
        return jsonify({'success': False, 'message': 'Solo se pueden eliminar comprobantes en operaciones en proceso'}), 400

    try:
        # Obtener la lista de comprobantes
        proofs = operation.operator_proofs or []

        # Verificar que el proof_id esté dentro del rango
        if proof_id < 0 or proof_id >= len(proofs):
            return jsonify({'success': False, 'message': 'Comprobante no encontrado'}), 404

        # Eliminar el comprobante de Cloudinary si existe
        proof_to_delete = proofs[proof_id]
        if 'comprobante_url' in proof_to_delete:
            file_service = FileService()
            # Intentar eliminar de Cloudinary (no falla si no se puede)
            try:
                file_service.delete_file_from_url(proof_to_delete['comprobante_url'])
            except Exception as e:
                logger.warning(f"No se pudo eliminar archivo de Cloudinary: {e}")

        # Eliminar el comprobante de la lista
        proofs.pop(proof_id)
        operation.operator_proofs = proofs
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Comprobante eliminado correctamente',
            'proofs': operation.operator_proofs
        })

    except Exception as e:
        db.session.rollback()
        logger.error(f"Error al eliminar comprobante: {e}")
        return jsonify({'success': False, 'message': f'Error al eliminar comprobante: {str(e)}'}), 500


@operations_bp.route('/api/mark_notes_read/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Operador', 'Master')
def mark_notes_read(operation_id):
    """
    API: Marcar notas como leídas por el usuario actual

    POST: Marca las notas de la operación como leídas por el usuario autenticado
    """
    from app.extensions import db
    from app.models.operation import Operation

    operation = db.session.get(Operation, operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    try:
        # Marcar notas como leídas por el usuario actual
        operation.mark_notes_as_read(current_user.id)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Notas marcadas como leídas',
            'notes_read_by': operation.notes_read_by
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500


@operations_bp.route('/api/check_pending_operations', methods=['GET'])
@login_required
def check_pending_operations():
    """
    API: Verificar operaciones en estado 'En proceso' que requieren atención (Operador)

    Retorna operaciones que:
    - Están en estado 'En proceso'
    - Han estado en ese estado por 10 minutos o más

    Returns:
        JSON con lista de operaciones que necesitan atención y tiempo transcurrido
    """
    # Si el usuario no es Operador, retornar vacío (no error)
    if current_user.role != 'Operador':
        return jsonify({
            'success': True,
            'pending_operations': [],
            'count': 0
        })

    from app.extensions import db
    from app.models.operation import Operation
    from sqlalchemy import and_
    from datetime import datetime

    try:
        # Obtener fecha actual en Perú
        now = now_peru()
        start_of_day = datetime(now.year, now.month, now.day, 0, 0, 0)
        end_of_day = datetime(now.year, now.month, now.day, 23, 59, 59)

        # Obtener operaciones en proceso asignadas al operador actual DEL DÍA ACTUAL
        operations = Operation.query.filter(
            and_(
                Operation.status == 'En proceso',
                Operation.in_process_since.isnot(None),
                Operation.assigned_operator_id == current_user.id,  # Solo sus operaciones asignadas
                Operation.created_at >= start_of_day,  # Solo operaciones del día actual
                Operation.created_at <= end_of_day
            )
        ).all()
    except Exception as e:
        # Si falla la consulta por otra razón, retornar vacío
        return jsonify({
            'success': True,
            'pending_operations': [],
            'count': 0
        })

    pending_operations = []
    current_time = now_peru()

    for operation in operations:
        time_in_process = operation.get_time_in_process_minutes()

        # Solo incluir si ha pasado 10 minutos o más
        if time_in_process and time_in_process >= 10:
            # Determinar si debe mostrar notificación
            # Primera notificación: a los 10 minutos
            # Notificaciones subsiguientes: cada 10 minutos (20, 30, 40, etc.)
            should_alert = (time_in_process % 10 == 0)

            op_data = operation.to_dict(include_relations=True)
            op_data['time_in_process_minutes'] = time_in_process
            op_data['should_alert'] = should_alert
            pending_operations.append(op_data)

    return jsonify({
        'success': True,
        'pending_operations': pending_operations,
        'count': len(pending_operations)
    })


@operations_bp.route('/api/reassign_operator/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master')
def reassign_operator(operation_id):
    """
    API: Reasignar operador a una operación (Solo Master)

    POST JSON:
        new_operator_id: int - ID del nuevo operador

    Returns:
        JSON con resultado de la reasignación
    """
    from app.extensions import db
    from app.models.operation import Operation
    from app.models.user import User
    from app.models.audit_log import AuditLog

    data = request.get_json() or {}
    new_operator_id = data.get('new_operator_id')

    if not new_operator_id:
        return jsonify({'success': False, 'message': 'Debe especificar el nuevo operador'}), 400

    operation = db.session.get(Operation, operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operación no encontrada'}), 404

    # Validar que la operación esté en proceso
    if operation.status != 'En proceso':
        return jsonify({'success': False, 'message': 'Solo se pueden reasignar operaciones en proceso'}), 400

    # Validar que el nuevo operador exista y esté activo
    new_operator = db.session.get(User, new_operator_id)
    if not new_operator:
        return jsonify({'success': False, 'message': 'Operador no encontrado'}), 404

    if new_operator.role != 'Operador':
        return jsonify({'success': False, 'message': 'El usuario seleccionado no es un operador'}), 400

    if new_operator.status != 'Activo':
        return jsonify({'success': False, 'message': 'El operador seleccionado no está activo'}), 400

    # Guardar operador anterior para el log
    old_operator_id = operation.assigned_operator_id
    old_operator_name = 'No asignado'
    if old_operator_id:
        old_operator = db.session.get(User, old_operator_id)
        old_operator_name = old_operator.username if old_operator else 'Desconocido'

    try:
        # Reasignar operador
        operation.assigned_operator_id = new_operator_id

        # Registrar en audit log
        AuditLog.log_action(
            user_id=current_user.id,
            action='REASSIGN_OPERATOR',
            entity='Operation',
            entity_id=operation.id,
            details=f'Operación {operation.operation_id} reasignada de {old_operator_name} a {new_operator.username}'
        )

        db.session.commit()

        # Notificar actualización general
        NotificationService.notify_operation_updated(operation, 'En proceso')

        # Notificar reasignación al operador anterior y al nuevo
        old_operator_obj = db.session.get(User, old_operator_id) if old_operator_id else None
        NotificationService.notify_operation_reassigned(
            operation=operation,
            old_operator=old_operator_obj,
            new_operator=new_operator,
            reassigned_by=current_user
        )

        return jsonify({
            'success': True,
            'message': f'Operación reasignada exitosamente a {new_operator.username}',
            'operation': operation.to_dict(include_relations=True)
        })

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500


@operations_bp.route('/api/get_active_operators', methods=['GET'])
@login_required
@require_role('Master')
def get_active_operators():
    """
    API: Obtener lista de operadores activos (Solo Master)

    Returns:
        JSON con lista de operadores activos
    """
    from app.models.user import User

    operators = User.query.filter(
        User.role == 'Operador',
        User.status == 'Activo'
    ).all()

    operators_list = [{
        'id': op.id,
        'username': op.username,
        'email': op.email
    } for op in operators]

    return jsonify({
        'success': True,
        'operators': operators_list,
        'count': len(operators_list)
    })


@operations_bp.route('/api/version', methods=['GET'])
def get_version():
    """
    API: Obtener versión del deploy (público)

    Returns:
        JSON con información de versión
    """
    import os

    version_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), '..', 'VERSION.txt')
    version_info = 'VERSION FILE NOT FOUND'

    try:
        if os.path.exists(version_file):
            with open(version_file, 'r') as f:
                version_info = f.read().strip()
    except Exception as e:
        version_info = f'ERROR READING VERSION: {str(e)}'

    return jsonify({
        'success': True,
        'version': version_info,
        'timestamp': '2025-12-17 16:30'
    })




@operations_bp.route('/api/revert_completed/<int:operation_id>', methods=['POST'])
@login_required
@require_role('Master')
def revert_completed_operation(operation_id):
    """
    EMERGENCIA: Revierte una operacion de 'Completada' a 'En proceso'.
    Solo Master. Anula el asiento contable y crea el contra-asiento.
    Todo se ejecuta en una sola transaccion atomica.
    """
    from app.extensions import db
    from app.models.operation import Operation
    from app.models.journal_entry import JournalEntry
    from app.models.journal_entry_line import JournalEntryLine
    from app.models.audit_log import AuditLog
    from app.models.journal_sequence import JournalSequence
    from app.models.accounting_period import AccountingPeriod
    from decimal import Decimal
    from datetime import date as date_type

    operation = db.session.get(Operation, operation_id)
    if not operation:
        return jsonify({'success': False, 'message': 'Operacion no encontrada'}), 404

    if operation.status != 'Completada':
        return jsonify({
            'success': False,
            'message': 'La operacion esta en estado "' + operation.status + '", no "Completada"'
        }), 400

    try:
        journal_anulado_number = None
        reversal_entry_number = None
        today = date_type.today()

        # 1. Buscar asiento activo asociado a la operacion
        journal_entry = JournalEntry.query.filter_by(
            source_type='operation',
            source_id=operation.id,
            entry_type='operacion_completada',
            status='activo'
        ).order_by(JournalEntry.id.desc()).first()

        if journal_entry:
            # 2. Marcar asiento original como anulado
            journal_entry.status = 'anulado'
            journal_anulado_number = journal_entry.entry_number
            db.session.flush()

            # 3. Obtener lineas originales
            original_lines = JournalEntryLine.query.filter_by(
                journal_entry_id=journal_entry.id
            ).order_by(JournalEntryLine.line_order).all()

            # 4. Obtener o crear periodo contable
            period = AccountingPeriod.query.filter_by(
                year=today.year, month=today.month
            ).first()
            if not period:
                period = AccountingPeriod(
                    year=today.year, month=today.month, status='abierto'
                )
                db.session.add(period)
                db.session.flush()

            # 5. Generar numero de asiento (SELECT FOR UPDATE para evitar duplicados)
            seq = (
                db.session.query(JournalSequence)
                .filter_by(year=today.year)
                .with_for_update()
                .first()
            )
            if not seq:
                seq = JournalSequence(year=today.year, last_number=0)
                db.session.add(seq)
                db.session.flush()
            seq.last_number += 1
            reversal_entry_number = 'AS-' + str(today.year) + '-' + str(seq.last_number).zfill(4)

            # 6. Crear el contra-asiento (DEBE/HABER invertidos)
            total_debe  = sum(l.haber or Decimal('0') for l in original_lines)
            total_haber = sum(l.debe  or Decimal('0') for l in original_lines)

            reversal_entry = JournalEntry(
                entry_number=reversal_entry_number,
                period_id=period.id,
                entry_date=today,
                description='ANULACION ' + journal_entry.description,
                entry_type='reversal_operacion',
                source_type='operation',
                source_id=operation.id,
                total_debe=total_debe,
                total_haber=total_haber,
                status='activo',
                created_by=current_user.id,
            )
            db.session.add(reversal_entry)
            db.session.flush()

            for i, line in enumerate(original_lines, start=1):
                rline = JournalEntryLine(
                    journal_entry_id=reversal_entry.id,
                    account_code=line.account_code,
                    description='REVERSAL ' + (line.description or ''),
                    debe=line.haber or Decimal('0'),
                    haber=line.debe or Decimal('0'),
                    currency=line.currency or 'PEN',
                    amount_usd=line.amount_usd,
                    exchange_rate=line.exchange_rate,
                    line_order=i,
                )
                db.session.add(rline)

        # 7. Revertir estado de la operacion
        operation.status = 'En proceso'
        operation.completed_at = None
        operation.in_process_since = now_peru()

        # 8. Registrar en audit log
        AuditLog.log_action(
            user_id=current_user.id,
            action='REVERT_COMPLETED',
            entity='Operation',
            entity_id=operation.id,
            details=(
                'Operacion ' + operation.operation_id +
                ' revertida Completada->En proceso. ' +
                'Asiento anulado: ' + (journal_anulado_number or 'ninguno') +
                '. Contra-asiento: ' + (reversal_entry_number or 'no creado') + '.'
            )
        )

        # 9. Un solo commit atomico
        db.session.commit()

        return jsonify({
            'success': True,
            'message': 'Operacion ' + operation.operation_id + ' revertida a "En proceso".',
            'journal_anulado': journal_anulado_number,
            'contra_asiento': reversal_entry_number,
            'operation': operation.to_dict()
        })

    except Exception as e:
        db.session.rollback()
        logger.error('[REVERT] Error al revertir ' + getattr(operation, 'operation_id', '?') + ': ' + str(e))
        return jsonify({'success': False, 'message': 'Error: ' + str(e)}), 500


@operations_bp.route('/api/force_complete/<string:operation_code>', methods=['POST'])
@csrf.exempt
@login_required
@require_role('Master')
def force_complete_operation(operation_code):
    """ADMIN: Fuerza estado Completada sin validar transiciones. Solo Master."""
    from app.extensions import db
    from app.models.operation import Operation
    op = Operation.query.filter_by(operation_id=operation_code).first()
    if not op:
        return jsonify({'success': False, 'message': f'Operación {operation_code} no encontrada'}), 404
    from app.utils.formatters import now_peru
    old_status = op.status
    op.status = 'Completada'
    if not op.completed_at:
        op.completed_at = now_peru()
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    return jsonify({'success': True, 'operation_id': op.operation_id,
                    'old_status': old_status, 'new_status': 'Completada'})


@operations_bp.route('/api/<string:operation_code>/generate-invoice', methods=['POST'])
@csrf.exempt
@login_required
@require_role('Master', 'Trader')
def generate_invoice(operation_code):
    """Reintenta la generación de boleta/factura NubeFact para una operación."""
    from app.models.operation import Operation
    from app.models.invoice import Invoice

    operation = Operation.query.filter_by(operation_id=operation_code).first()
    if not operation:
        return jsonify({'success': False, 'message': f'Operación {operation_code} no encontrada'}), 404

    # Si ya existe boleta aceptada no se regenera
    existing = Invoice.query.filter_by(operation_id=operation.id, status='Aceptado').first()
    if existing:
        return jsonify({
            'success': True,
            'message': 'Ya existe comprobante aceptado',
            'invoice_number': existing.invoice_number,
            'pdf_url': existing.nubefact_enlace_pdf
        })

    if not InvoiceService.is_enabled():
        return jsonify({'success': False, 'message': 'Facturación electrónica deshabilitada en config'}), 400

    success, message, invoice = InvoiceService.generate_invoice_for_operation(operation.id)

    if success and invoice:
        return jsonify({
            'success': True,
            'message': 'Comprobante generado correctamente',
            'invoice_number': invoice.invoice_number,
            'pdf_url': invoice.nubefact_enlace_pdf
        })
    else:
        return jsonify({
            'success': False,
            'message': message,
            'invoice_number': invoice.invoice_number if invoice else None,
            'error': invoice.error_message if invoice else None
        }), 400


@operations_bp.route('/api/<string:operation_code>/resend-email', methods=['POST'])
@csrf.exempt
@login_required
@require_role('Master', 'Trader')
def resend_email(operation_code):
    """Reenvía el email de operación completada."""
    from app.models.operation import Operation
    from app.services.email_service import EmailService

    operation = Operation.query.filter_by(operation_id=operation_code).first()
    if not operation:
        return jsonify({'success': False, 'message': f'Operación {operation_code} no encontrada'}), 404

    if operation.status != 'Completada':
        return jsonify({'success': False, 'message': f'La operación no está completada (estado: {operation.status})'}), 400

    success, message = EmailService.send_completed_operation_email(operation)

    return jsonify({'success': success, 'message': message})
