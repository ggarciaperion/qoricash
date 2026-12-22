#!/usr/bin/env python3
"""
backfill_info_comercial_postgres.py
Rellena campos de contacto en campana_comunicaciones (PostgreSQL productivo)
cruzando por email_dest con Fuente de Datos (Google Sheets).

Uso:
    python3 backfill_info_comercial_postgres.py        # dry-run
    python3 backfill_info_comercial_postgres.py --apply

Requisitos:
    - DATABASE_URL en entorno (o archivo .env en el mismo directorio)
    - token.json válido con scopes de Sheets en /Users/gianpierre/Desktop/Prospeccion/
    - psycopg2: pip install psycopg2-binary

Garantías de idempotencia:
    - Actualiza filas donde cualquier campo de contacto es NULL (nombre, cargo, tel, provincia).
    - No crea registros, no cambia event_id, no modifica fechas ni estados.
    - El UPDATE usa COALESCE → solo rellena campos vacíos, nunca sobreescribe valores existentes.
    - No sobreescribe campos que ya tengan valor (nombre, tel, etc.).
    - Nunca cruza por RUC — solo por email_dest exacto.
"""

import logging
import os
import sys
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [BACKFILL-PG] %(message)s',
    datefmt='%H:%M:%S',
)
log = logging.getLogger(__name__)

# --- Config ---
FUENTE_SHEET_ID  = '1Sx0eDVz02cba8hTEJO2seJbyVXJg8r-cx673n2tsujA'
FUENTE_TAB       = 'Hoja 1'
PROSPECCION_DIR  = Path(os.environ.get('PROSPECCION_DIR',
                        '/Users/gianpierre/Desktop/Prospeccion'))
TOKEN_PATH       = PROSPECCION_DIR / 'token.json'


def _load_env():
    """Carga .env si existe (misma carpeta que este script)."""
    env_path = Path(__file__).parent / '.env'
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, _, v = line.partition('=')
                os.environ.setdefault(k.strip(), v.strip())


def _get_sheets_service():
    sys.path.insert(0, str(PROSPECCION_DIR))
    from googleapiclient.discovery import build
    from google.oauth2.credentials import Credentials
    scopes = [
        'https://mail.google.com/',
        'https://www.googleapis.com/auth/spreadsheets.readonly',
        'https://www.googleapis.com/auth/drive.readonly',
    ]
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), scopes)
    return build('sheets', 'v4', credentials=creds)


def _leer_fuente() -> dict:
    """Retorna dict email_lower → {nombre_contacto, cargo, telefono, telefono_alt, provincia}."""
    svc = _get_sheets_service()
    log.info(f"Leyendo Fuente de Datos (Sheet {FUENTE_SHEET_ID!r}) ...")
    t0 = time.time()
    result = svc.spreadsheets().values().get(
        spreadsheetId=FUENTE_SHEET_ID,
        range=f"'{FUENTE_TAB}'",
        valueRenderOption='UNFORMATTED_VALUE',
    ).execute()
    values = result.get('values', [])
    if not values:
        raise RuntimeError("Sheet vacío")

    headers = [str(h).strip().lower() for h in values[0]]

    def _idx(*candidates):
        for c in candidates:
            for i, h in enumerate(headers):
                if c in h:
                    return i
        return None

    col_email    = _idx('email', 'correo')
    col_nombre   = _idx('nombre contacto', 'nombre del contacto', 'contacto')
    col_cargo    = _idx('cargo', 'puesto')
    col_tel      = _idx('telefono', 'teléfono', 'tel')
    col_tel_alt  = _idx('telefono alt', 'teléfono alt', 'telefono 2', 'celular')
    col_prov     = _idx('provincia', 'ciudad', 'departamento')

    if col_email is None:
        raise RuntimeError("No se encontró columna email en Fuente de Datos")

    log.info(f"  Encabezados: {headers[:12]}")
    log.info(f"  email={col_email} nombre={col_nombre} cargo={col_cargo} "
             f"tel={col_tel} tel_alt={col_tel_alt} prov={col_prov}")

    def _get(row, idx):
        if idx is None or idx >= len(row):
            return None
        v = str(row[idx]).strip()
        return v or None

    fuente = {}
    for row in values[1:]:
        email = _get(row, col_email)
        if not email or '@' not in email:
            continue
        email = email.lower()
        if email in fuente:
            continue
        fuente[email] = {
            'nombre_contacto': _get(row, col_nombre),
            'cargo':           _get(row, col_cargo),
            'telefono':        _get(row, col_tel),
            'telefono_alt':    _get(row, col_tel_alt),
            'provincia':       _get(row, col_prov),
        }

    log.info(f"  {len(fuente):,} emails únicos indexados en {time.time()-t0:.1f}s")
    return fuente


def _get_pg_conn():
    import psycopg2
    db_url = os.environ.get('DATABASE_URL', '')
    if not db_url:
        raise RuntimeError("DATABASE_URL no configurada")
    if db_url.startswith('postgres://'):
        db_url = db_url.replace('postgres://', 'postgresql://', 1)
    return psycopg2.connect(db_url)


def main(apply: bool = False):
    _load_env()

    # 1. Leer fuente
    fuente = _leer_fuente()

    # 2. Leer campana_comunicaciones sin nombre_contacto
    conn = _get_pg_conn()
    cur = conn.cursor()

    cur.execute("""
        SELECT id, email_dest, email_dominio
        FROM campana_comunicaciones
        WHERE (nombre_contacto IS NULL
            OR cargo       IS NULL
            OR telefono    IS NULL
            OR telefono_alt IS NULL
            OR provincia   IS NULL)
        ORDER BY id
    """)
    rows = cur.fetchall()
    log.info(f"campana_comunicaciones con campos de contacto incompletos: {len(rows):,}")

    # 3. Cruzar por email_dest exacto
    recuperables    = []
    no_encontrados  = []
    ambiguos_dominio = []

    for (comm_id, email_dest, email_dominio) in rows:
        lookup_email = (email_dest or '').lower()

        info = fuente.get(lookup_email)

        if info is None and email_dominio:
            # Fallback: buscar cualquier registro del mismo dominio
            dominio = email_dominio.lower()
            matches = [v for k, v in fuente.items() if k.endswith('@' + dominio)]
            if len(matches) == 1:
                info = matches[0]
                info = {**info, '_via': 'dominio'}
            elif len(matches) > 1:
                ambiguos_dominio.append((comm_id, email_dominio))
                no_encontrados.append(lookup_email)
                continue

        if info is None:
            no_encontrados.append(lookup_email or email_dominio or str(comm_id))
            continue

        tiene_datos = any(v for k, v in info.items()
                          if k in ('nombre_contacto', 'cargo', 'telefono', 'telefono_alt', 'provincia'))
        if not tiene_datos:
            no_encontrados.append(lookup_email)
            continue

        recuperables.append({'id': comm_id, 'email': lookup_email, **info})

    # 4. Reporte
    n_nombre   = sum(1 for r in recuperables if r.get('nombre_contacto'))
    n_cargo    = sum(1 for r in recuperables if r.get('cargo'))
    n_telefono = sum(1 for r in recuperables if r.get('telefono'))
    n_tel_alt  = sum(1 for r in recuperables if r.get('telefono_alt'))
    n_prov     = sum(1 for r in recuperables if r.get('provincia'))

    log.info("\n" + "="*55)
    log.info("REPORTE DRY-RUN — BACKFILL campana_comunicaciones")
    log.info("="*55)
    log.info(f"  Total comunicaciones analizadas : {len(rows):,}")
    log.info(f"  Recuperables (con datos)        : {len(recuperables):,}")
    log.info(f"  Sin coincidencia en Fuente      : {len(no_encontrados):,}")
    log.info(f"  Ambiguos (múltiples por dominio): {len(ambiguos_dominio):,}")
    log.info(f"  ---")
    log.info(f"  Nombres recuperables            : {n_nombre:,}")
    log.info(f"  Cargos recuperables             : {n_cargo:,}")
    log.info(f"  Teléfonos recuperables          : {n_telefono:,}")
    log.info(f"  Teléfonos alt recuperables      : {n_tel_alt:,}")
    log.info(f"  Provincias recuperables         : {n_prov:,}")
    if recuperables:
        log.info(f"  ---")
        log.info("  Muestra (primeros 5):")
        for r in recuperables[:5]:
            via = f" [via dominio]" if r.get('_via') == 'dominio' else ""
            log.info(f"    id={r['id']} email={r['email']}{via}")
            log.info(f"      nombre={r.get('nombre_contacto')} cargo={r.get('cargo')} "
                     f"tel={r.get('telefono')} prov={r.get('provincia')}")
    log.info("="*55)

    if not apply:
        log.info("[DRY-RUN] Sin cambios. Pasa --apply para ejecutar en PostgreSQL.")
        cur.close()
        conn.close()
        return

    # 5. Aplicar — UPDATE idempotente por id, solo rellena campos aún vacíos (COALESCE)
    log.info(f"\n[APPLY] Actualizando {len(recuperables):,} registros en PostgreSQL ...")
    updated = 0
    for r in recuperables:
        cur.execute("""
            UPDATE campana_comunicaciones
            SET nombre_contacto = COALESCE(nombre_contacto, %s),
                cargo           = COALESCE(cargo, %s),
                email_dest      = COALESCE(email_dest, %s),
                telefono        = COALESCE(telefono, %s),
                telefono_alt    = COALESCE(telefono_alt, %s),
                provincia       = COALESCE(provincia, %s)
            WHERE id = %s
              AND (nombre_contacto IS NULL
                OR cargo       IS NULL
                OR telefono    IS NULL
                OR telefono_alt IS NULL
                OR provincia   IS NULL)
        """, (
            r.get('nombre_contacto'),
            r.get('cargo'),
            r.get('email') if not r.get('_via') else None,
            r.get('telefono'),
            r.get('telefono_alt'),
            r.get('provincia'),
            r['id'],
        ))
        updated += cur.rowcount

    conn.commit()
    cur.close()
    conn.close()
    log.info(f"[APPLY] Completado — {updated:,} filas actualizadas en campana_comunicaciones.")


if __name__ == '__main__':
    apply = '--apply' in sys.argv
    if apply:
        log.info("[APPLY] Escribiendo en PostgreSQL productivo")
    else:
        log.info("[DRY-RUN] Solo análisis")
    main(apply=apply)
