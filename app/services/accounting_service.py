"""
Servicio de Contabilidad para QoriCash Trading V2

Maneja la lógica de amarres contables, neteo y reportes
"""
from app.extensions import db
from app.models import Operation, AccountingMatch, AccountingBatch, Client
from app.utils.formatters import now_peru
from sqlalchemy import func, and_, or_
from sqlalchemy.orm import joinedload
from datetime import datetime, date
from decimal import Decimal


class AccountingService:
    """Servicio de contabilidad y neteo"""

    @staticmethod
    def get_available_operations(fecha_inicio=None, fecha_fin=None, operation_type=None, exclude_user_id=None):
        """
        Obtener operaciones completadas disponibles para amarrar

        Args:
            fecha_inicio: Fecha de inicio (opcional)
            fecha_fin: Fecha de fin (opcional)
            operation_type: 'Compra' o 'Venta' (opcional)
            exclude_user_id: ID de usuario a excluir (ej. demo_trader)

        Returns:
            list: Lista de operaciones disponibles
        """
        query = Operation.query.options(
            joinedload(Operation.client),
            joinedload(Operation.user),
        ).filter(
            Operation.status == 'Completada'
        )

        if exclude_user_id:
            query = query.filter(Operation.user_id != exclude_user_id)

        if operation_type:
            query = query.filter(Operation.operation_type == operation_type)

        if fecha_inicio:
            if isinstance(fecha_inicio, str):
                fecha_inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
            query = query.filter(or_(
                Operation.completed_at == None,
                func.date(Operation.completed_at) >= fecha_inicio
            ))

        if fecha_fin:
            if isinstance(fecha_fin, str):
                fecha_fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            query = query.filter(or_(
                Operation.completed_at == None,
                func.date(Operation.completed_at) <= fecha_fin
            ))

        return query.order_by(Operation.completed_at.desc()).all()

    @staticmethod
    def get_matched_amount_for_operation(operation_id):
        """
        Calcular cuánto USD de una operación ya está amarrado

        Args:
            operation_id: ID de la operación

        Returns:
            Decimal: Monto USD ya amarrado
        """
        buy_matches = db.session.query(func.sum(AccountingMatch.matched_amount_usd)).filter(
            AccountingMatch.buy_operation_id == operation_id,
            AccountingMatch.status == 'Activo'
        ).scalar() or Decimal('0')

        sell_matches = db.session.query(func.sum(AccountingMatch.matched_amount_usd)).filter(
            AccountingMatch.sell_operation_id == operation_id,
            AccountingMatch.status == 'Activo'
        ).scalar() or Decimal('0')

        return max(buy_matches, sell_matches)

    @staticmethod
    def get_available_amount_for_operation(operation_id):
        """
        Calcular cuánto USD disponible queda en una operación para amarrar

        Args:
            operation_id: ID de la operación

        Returns:
            Decimal: Monto USD disponible
        """
        operation = db.session.get(Operation, operation_id)
        if not operation:
            return Decimal('0')

        matched_amount = AccountingService.get_matched_amount_for_operation(operation_id)
        available = Decimal(str(operation.amount_usd)) - matched_amount

        return max(available, Decimal('0'))

    @staticmethod
    def create_match(buy_operation_id, sell_operation_id, matched_amount_usd, user_id, notes=None):
        """
        Crear un amarre entre una operación de compra y una de venta

        Args:
            buy_operation_id: ID de operación de compra
            sell_operation_id: ID de operación de venta
            matched_amount_usd: Monto USD a amarrar
            user_id: ID del usuario que crea el match
            notes: Notas adicionales

        Returns:
            tuple: (success, message, match)
        """
        try:
            # Validar operaciones
            buy_op = db.session.get(Operation, buy_operation_id)
            sell_op = db.session.get(Operation, sell_operation_id)

            if not buy_op or not sell_op:
                return False, 'Operación no encontrada', None

            if buy_op.operation_type != 'Compra':
                return False, 'La primera operación debe ser de tipo Compra', None

            if sell_op.operation_type != 'Venta':
                return False, 'La segunda operación debe ser de tipo Venta', None

            if buy_op.status != 'Completada' or sell_op.status != 'Completada':
                return False, 'Ambas operaciones deben estar completadas', None

            # Validar montos disponibles
            buy_available = AccountingService.get_available_amount_for_operation(buy_operation_id)
            sell_available = AccountingService.get_available_amount_for_operation(sell_operation_id)

            matched_amount = Decimal(str(matched_amount_usd))

            if matched_amount > buy_available:
                return False, f'Monto excede lo disponible en la operación de compra (disponible: ${buy_available})', None

            if matched_amount > sell_available:
                return False, f'Monto excede lo disponible en la operación de venta (disponible: ${sell_available})', None

            # ── TCs y bases ───────────────────────────────────────────────
            buy_tc   = Decimal(str(buy_op.exchange_rate))
            sell_tc  = Decimal(str(sell_op.exchange_rate))
            buy_base = Decimal(str(buy_op.base_rate))  if buy_op.base_rate  else buy_tc
            sell_base = Decimal(str(sell_op.base_rate)) if sell_op.base_rate else sell_tc

            # Utilidad total del match
            profit_pen = (sell_tc - buy_tc) * matched_amount
            profit_percentage = ((sell_tc - buy_tc) / buy_tc) * Decimal('100') if buy_tc > 0 else Decimal('0')

            # ── Desglose de utilidad por actor ────────────────────────────────
            # El Master SIEMPRE representa al mercado (tiene prioridad sobre todo)
            buy_user  = buy_op.user  if buy_op  else None
            sell_user = sell_op.user if sell_op else None
            buy_is_market  = buy_user  and buy_user.role in ('Master', 'Presidente de Negocios')
            sell_is_market = sell_user and sell_user.role in ('Master', 'Presidente de Negocios')

            # Calcular márgenes (fórmula común para todos los tipos):
            #   trader_buy  = (base_compra - tc_compra) × USD  ← margen del trader compra
            #   trader_sell = (tc_venta - base_venta)   × USD  ← margen del trader venta
            #   house       = (base_venta - base_compra) × USD ← spread entre bases (QoriCash)
            trader_buy_profit  = (buy_base  - buy_tc)   * matched_amount
            trader_sell_profit = (sell_tc   - sell_base) * matched_amount
            house_profit       = (sell_base - buy_base)  * matched_amount

            if buy_is_market or sell_is_market:
                # Master/Admin en cualquier lado = contraparte de mercado → Hedge
                # El margen del lado mercado alimenta house_profit (QoriCash), no trader profit
                match_type = 'market_hedge'
                if buy_is_market:
                    # La pierna compra es de QoriCash → su margen va a house
                    house_profit       = house_profit + trader_buy_profit
                    trader_buy_profit  = Decimal('0')
                if sell_is_market:
                    # La pierna venta es de QoriCash → su margen va a house
                    house_profit       = house_profit + trader_sell_profit
                    trader_sell_profit = Decimal('0')
            elif (buy_op.client_id is not None
                  and buy_op.client_id == sell_op.client_id
                  and buy_base == sell_base):
                # Mismo cliente + misma base → el trader solicitó amarrar estas operaciones
                # house_profit = 0 por definición (sell_base - buy_base = 0)
                match_type = 'self_match'
            else:
                # Clientes distintos O mismo cliente con bases diferentes
                # En ambos casos aplica la fórmula estándar:
                #   house gana el spread entre bases (puede ser 0 si bases son iguales)
                match_type = 'client_to_client'

            # ── Crear match ───────────────────────────────────────────────────
            match = AccountingMatch(
                buy_operation_id=buy_operation_id,
                sell_operation_id=sell_operation_id,
                matched_amount_usd=matched_amount,
                buy_exchange_rate=buy_tc,
                sell_exchange_rate=sell_tc,
                buy_base_rate=buy_base,
                sell_base_rate=sell_base,
                profit_pen=profit_pen,
                profit_percentage=profit_percentage,
                trader_buy_profit_pen=trader_buy_profit,
                trader_sell_profit_pen=trader_sell_profit,
                house_profit_pen=house_profit,
                match_type=match_type,
                status='Activo',
                notes=notes,
                created_by=user_id
            )

            db.session.add(match)
            db.session.flush()  # obtener match.id sin commit aún

            # ── Actualizar TraderDailyProfit en tiempo real ───────────────────
            AccountingService._apply_trader_profits(match, reverse=False)

            db.session.commit()

            # ── Reconocer ingreso diferencial en el Libro Diario ─────────────
            AccountingService._create_income_entry_for_match(match, user_id)

            return True, 'Match creado exitosamente', match

        except Exception as e:
            db.session.rollback()
            return False, f'Error al crear match: {str(e)}', None

    @staticmethod
    def delete_match(match_id, user_id):
        """
        Eliminar (anular) un match

        Args:
            match_id: ID del match
            user_id: ID del usuario

        Returns:
            tuple: (success, message)
        """
        try:
            match = db.session.get(AccountingMatch, match_id)
            if not match:
                return False, 'Match no encontrado'

            # Verificar período contable cerrado
            from app.models.accounting_period import AccountingPeriod
            match_date = match.created_at
            period = AccountingPeriod.query.filter_by(
                year=match_date.year, month=match_date.month
            ).first()
            if period and period.status == 'cerrado':
                months = ['Ene','Feb','Mar','Abr','May','Jun','Jul','Ago','Sep','Oct','Nov','Dic']
                label = f"{months[match_date.month - 1]} {match_date.year}"
                return False, (
                    f'El período {label} está cerrado. '
                    'Reabra el período contable antes de anular este amarre.'
                )

            if match.batch_id:
                batch = db.session.get(AccountingBatch, match.batch_id)
                if batch and batch.status == 'Cerrado':
                    return False, 'No se puede eliminar un match de un batch cerrado'

            batch_id = match.batch_id
            match.status = 'Anulado'

            # Revertir TraderDailyProfit antes del commit
            AccountingService._apply_trader_profits(match, reverse=True)

            db.session.commit()

            # ── Revertir asiento de ingreso del amarre en el Libro Diario ────
            AccountingService._reverse_income_entry_for_match(match, user_id)

            # Si pertenecía a un batch, recalcular totales y regenerar asiento contable
            if batch_id:
                batch = db.session.get(AccountingBatch, batch_id)
                if batch:
                    batch.calculate_totals()
                    AccountingService.generate_accounting_entry(batch)
                    db.session.commit()

            return True, 'Match anulado. Las operaciones están disponibles para un nuevo amarre.'

        except Exception as e:
            db.session.rollback()
            return False, f'Error al eliminar match: {str(e)}'

    @staticmethod
    def create_batch(match_ids, description, netting_date, user_id):
        """
        Crear un batch de neteo con múltiples matches

        Args:
            match_ids: Lista de IDs de matches
            description: Descripción del batch
            netting_date: Fecha del neteo
            user_id: ID del usuario

        Returns:
            tuple: (success, message, batch)
        """
        try:
            if not match_ids or len(match_ids) == 0:
                return False, 'Debe seleccionar al menos un match', None

            # Validar que los matches existan y estén activos
            matches = AccountingMatch.query.filter(
                AccountingMatch.id.in_(match_ids),
                AccountingMatch.status == 'Activo'
            ).all()

            if len(matches) != len(match_ids):
                return False, 'Algunos matches no existen o no están activos', None

            # Validar que ninguno esté en otro batch
            for match in matches:
                if match.batch_id:
                    return False, f'El match {match.id} ya pertenece a otro batch', None

            # Crear batch
            batch_code = AccountingBatch.generate_batch_code()

            if isinstance(netting_date, str):
                netting_date = datetime.strptime(netting_date, '%Y-%m-%d').date()

            batch = AccountingBatch(
                batch_code=batch_code,
                description=description,
                netting_date=netting_date,
                status='Abierto',
                created_by=user_id
            )

            db.session.add(batch)
            db.session.flush()  # Para obtener el ID

            # Asignar matches al batch
            for match in matches:
                match.batch_id = batch.id

            # Calcular totales
            batch.calculate_totals()

            # Generar asiento contable automático
            AccountingService.generate_accounting_entry(batch)

            db.session.commit()

            return True, 'Batch creado exitosamente', batch

        except Exception as e:
            db.session.rollback()
            return False, f'Error al crear batch: {str(e)}', None

    @staticmethod
    def generate_accounting_entry(batch):
        """
        Generar asiento contable automático para un batch

        Args:
            batch: Instancia de AccountingBatch
        """
        entry = []

        # DEBE: Efectivo recibido (ventas en PEN)
        if batch.total_sells_pen > 0:
            entry.append({
                'cuenta': '101 - Caja y Bancos',
                'debe': float(batch.total_sells_pen),
                'haber': 0,
                'glosa': f'Por venta de USD {float(batch.total_sells_usd):,.2f} - Batch {batch.batch_code}'
            })

        # HABER: Efectivo entregado (compras en PEN)
        if batch.total_buys_pen > 0:
            entry.append({
                'cuenta': '101 - Caja y Bancos',
                'debe': 0,
                'haber': float(batch.total_buys_pen),
                'glosa': f'Por compra de USD {float(batch.total_buys_usd):,.2f} - Batch {batch.batch_code}'
            })

        # DEBE: Moneda extranjera recibida (compras en USD)
        if batch.total_buys_usd > 0:
            entry.append({
                'cuenta': '104 - Moneda Extranjera',
                'debe': float(batch.total_buys_usd),
                'haber': 0,
                'glosa': f'Por compra de USD - Batch {batch.batch_code}'
            })

        # HABER: Moneda extranjera entregada (ventas en USD)
        if batch.total_sells_usd > 0:
            entry.append({
                'cuenta': '104 - Moneda Extranjera',
                'debe': 0,
                'haber': float(batch.total_sells_usd),
                'glosa': f'Por venta de USD - Batch {batch.batch_code}'
            })

        # Utilidad o pérdida
        if batch.total_profit_pen > 0:
            # HABER: Ganancia
            entry.append({
                'cuenta': '776 - Ganancia por diferencia de cambio',
                'debe': 0,
                'haber': float(batch.total_profit_pen),
                'glosa': f'Utilidad neta del neteo - Batch {batch.batch_code}'
            })
        elif batch.total_profit_pen < 0:
            # DEBE: Pérdida
            entry.append({
                'cuenta': '676 - Pérdida por diferencia de cambio',
                'debe': abs(float(batch.total_profit_pen)),
                'haber': 0,
                'glosa': f'Pérdida neta del neteo - Batch {batch.batch_code}'
            })

        batch.accounting_entry = entry

    @staticmethod
    def _apply_trader_profits(match, reverse: bool = False):
        """
        Actualiza TraderDailyProfit en tiempo real al crear o anular un match.

        Reglas de distribución:
          self_match          → trader_buy_profit_pen al trader compra
                                trader_sell_profit_pen al trader venta
                                house_profit_pen = 0 (misma base → sin spread para QoriCash)
          client_to_client    → trader_buy_profit_pen al trader compra
                                trader_sell_profit_pen al trader venta
                                house_profit_pen queda en QoriCash (no se asigna)
          market_hedge        → trader_buy_profit_pen al trader compra solamente

        Si reverse=True, resta en lugar de sumar (para anulaciones).
        """
        from app.models.trader_daily_profit import TraderDailyProfit
        from app.utils.formatters import now_peru

        try:
            sign = Decimal('-1') if reverse else Decimal('1')

            buy_op  = match.buy_operation
            sell_op = match.sell_operation

            # Fecha del profit = fecha de la operación más reciente del match
            profit_date = (buy_op.completed_at.date()
                           if buy_op and buy_op.completed_at
                           else now_peru().date())

            def _add_profit(user_id, amount: Decimal):
                if user_id is None or amount == 0:
                    return
                record = TraderDailyProfit.query.filter_by(
                    user_id=user_id,
                    profit_date=profit_date,
                ).first()
                if record:
                    record.profit_amount_pen = Decimal(str(record.profit_amount_pen)) + amount
                else:
                    record = TraderDailyProfit(
                        user_id=user_id,
                        profit_date=profit_date,
                        profit_amount_pen=amount,
                    )
                    db.session.add(record)

            match_type = match.match_type or 'client_to_client'

            if match_type == 'self_match':
                # Mismo cliente + misma base → house = 0, cada trader cobra su margen
                _add_profit(
                    buy_op.user_id if buy_op else None,
                    sign * Decimal(str(match.trader_buy_profit_pen or 0)),
                )
                _add_profit(
                    sell_op.user_id if sell_op else None,
                    sign * Decimal(str(match.trader_sell_profit_pen or 0)),
                )

            elif match_type == 'client_to_client':
                _add_profit(
                    buy_op.user_id  if buy_op  else None,
                    sign * Decimal(str(match.trader_buy_profit_pen  or 0)),
                )
                _add_profit(
                    sell_op.user_id if sell_op else None,
                    sign * Decimal(str(match.trader_sell_profit_pen or 0)),
                )
                # house_profit_pen queda en QoriCash — no se asigna a ningún trader

            elif match_type == 'market_hedge':
                # Identificar qué lado es el mercado (Master) y cuál es el trader
                buy_user_role  = buy_op.user.role  if buy_op  and buy_op.user  else None
                sell_user_role = sell_op.user.role if sell_op and sell_op.user else None

                if buy_user_role == 'Master':
                    # Compra es mercado → trader está en el lado venta
                    _add_profit(
                        sell_op.user_id if sell_op else None,
                        sign * Decimal(str(match.trader_sell_profit_pen or 0)),
                    )
                else:
                    # Venta es mercado (caso típico) → trader está en el lado compra
                    _add_profit(
                        buy_op.user_id if buy_op else None,
                        sign * Decimal(str(match.trader_buy_profit_pen or 0)),
                )
                # house_profit_pen = margen QoriCash sobre precio de mercado vs base del trader

        except Exception as exc:
            import logging
            logging.getLogger(__name__).error(
                f'[Accounting] Error actualizando TraderDailyProfit '
                f'para match {match.id}: {exc}'
            )

    @staticmethod
    def _create_journal_entry_for_batch(batch, user_id):
        """
        Crea el asiento en el Libro Diario para el diferencial cambiario del batch.
        Solo registra la ganancia/pérdida neta (spread) — los movimientos bancarios
        individuales ya están en los asientos de cada operación completada.

        Ganancia: DEBE 1699 / HABER 7711
        Pérdida:  DEBE 6762 / HABER 1699

        Se usa 1699 (Otras cuentas por cobrar — cuenta puente FX) como contrapartida
        para no duplicar el cash ya capturado en operaciones. Esta cuenta refleja el
        margen cambiario embebido en la posición bancaria y se concilia a fin de período.

        IDEMPOTENCIA: se omite si los matches del batch ya tienen asientos individuales
        (calce_match) para evitar doble reconocimiento de ingresos.
        """
        from app.services.accounting.journal_service import JournalService
        from app.models.journal_entry import JournalEntry

        profit = Decimal(str(batch.total_profit_pen or 0))
        if profit == 0:
            return

        # Guard A-2: si ya existe un asiento calce_netting para este batch, salir
        existing = JournalEntry.query.filter_by(
            source_type='batch',
            source_id=batch.id,
            entry_type='calce_netting',
            status='activo',
        ).first()
        if existing:
            return

        # Guard A-2: si los matches del batch ya tienen asientos calce_match individuales,
        # el ingreso ya fue reconocido — no duplicar a nivel batch
        match_ids = [m.id for m in batch.matches] if batch.matches else []
        if match_ids:
            already_matched = JournalEntry.query.filter(
                JournalEntry.source_type == 'match',
                JournalEntry.source_id.in_(match_ids),
                JournalEntry.entry_type == 'calce_match',
                JournalEntry.status == 'activo',
            ).count()
            if already_matched > 0:
                import logging as _lg
                _lg.getLogger(__name__).info(
                    f'[Accounting] Batch {batch.batch_code}: '
                    f'{already_matched} matches ya tienen asientos calce_match — '
                    f'omitiendo calce_netting para evitar doble reconocimiento'
                )
                return

        if profit > 0:
            lines = [
                {
                    'account_code': '1699',
                    'description':  f'Puente FX — margen embebido en posición bancaria {batch.batch_code}',
                    'debe':  profit,
                    'haber': Decimal('0'),
                    'currency': 'PEN',
                },
                {
                    'account_code': '7711',
                    'description':  f'Ganancia diferencial cambiario – {batch.batch_code}',
                    'debe':  Decimal('0'),
                    'haber': profit,
                    'currency': 'PEN',
                },
            ]
        else:
            loss = abs(profit)
            lines = [
                {
                    'account_code': '6762',
                    'description':  f'Pérdida diferencial cambiario – {batch.batch_code}',
                    'debe':  loss,
                    'haber': Decimal('0'),
                    'currency': 'PEN',
                },
                {
                    'account_code': '1699',
                    'description':  f'Puente FX — margen embebido en posición bancaria {batch.batch_code}',
                    'debe':  Decimal('0'),
                    'haber': loss,
                    'currency': 'PEN',
                },
            ]

        entry_date = (
            batch.netting_date if isinstance(batch.netting_date, date)
            else date.today()
        )

        JournalService.create_entry(
            entry_type='calce_netting',
            description=f'Calce netting {batch.batch_code}',
            lines=lines,
            source_type='batch',
            source_id=batch.id,
            entry_date=entry_date,
            created_by=user_id,
        )

    @staticmethod
    def _create_income_entry_for_match(match, user_id):
        """
        Reconoce el ingreso por diferencial cambiario en el momento del amarre.

        Ganancia: DEBE 1699 / HABER 7711
        Pérdida:  DEBE 6762 / HABER 1699

        Se usa 1699 (Otras cuentas por cobrar — cuenta puente FX) como contrapartida
        para no duplicar el cash ya registrado en los asientos de operaciones. Esta
        cuenta refleja el margen cambiario embebido en la posición bancaria y se concilia
        a fin de período contra la posición real.

        El profit_pen representa el spread neto (sell_tc − buy_tc) × USD.
        Se usa source_type='match' y source_id=match.id para trazabilidad.
        """
        from app.services.accounting.journal_service import JournalService

        try:
            profit = Decimal(str(match.profit_pen or 0))
            if abs(profit) < Decimal('0.01'):
                return

            buy_id  = (match.buy_operation.operation_id
                       if match.buy_operation else str(match.buy_operation_id))
            sell_id = (match.sell_operation.operation_id
                       if match.sell_operation else str(match.sell_operation_id))

            if profit > 0:
                lines = [
                    {
                        'account_code': '1699',
                        'description':  f'Puente FX — margen embebido en posición bancaria, amarre #{match.id}',
                        'debe':  profit,
                        'haber': Decimal('0'),
                        'currency': 'PEN',
                    },
                    {
                        'account_code': '7711',
                        'description':  f'Ganancia diferencial cambiario — amarre #{match.id}',
                        'debe':  Decimal('0'),
                        'haber': profit,
                        'currency': 'PEN',
                    },
                ]
            else:
                loss = abs(profit)
                lines = [
                    {
                        'account_code': '6762',
                        'description':  f'Pérdida diferencial cambiario — amarre #{match.id}',
                        'debe':  loss,
                        'haber': Decimal('0'),
                        'currency': 'PEN',
                    },
                    {
                        'account_code': '1699',
                        'description':  f'Puente FX — margen embebido en posición bancaria, amarre #{match.id}',
                        'debe':  Decimal('0'),
                        'haber': loss,
                        'currency': 'PEN',
                    },
                ]

            entry_date = (
                match.created_at.date()
                if match.created_at else date.today()
            )

            tipo = 'Ganancia' if profit > 0 else 'Pérdida'
            JournalService.create_entry(
                entry_type  = 'calce_match',
                description = f'{tipo} FX amarre #{match.id} ({buy_id} × {sell_id})',
                lines       = lines,
                source_type = 'match',
                source_id   = match.id,
                entry_date  = entry_date,
                created_by  = user_id,
            )

        except Exception as exc:
            import logging
            logging.getLogger(__name__).error(
                f'[Accounting] Error creando asiento de amarre #{match.id}: {exc}'
            )

    @staticmethod
    def _reverse_income_entry_for_match(match, user_id):
        """
        Crea el asiento de reversión del ingreso reconocido al crear el amarre.
        Se llama automáticamente al anular un match.
        """
        from app.services.accounting.journal_service import JournalService
        from app.models.journal_entry import JournalEntry
        from app.models.journal_entry_line import JournalEntryLine

        try:
            original = JournalEntry.query.filter_by(
                source_type = 'match',
                source_id   = match.id,
                entry_type  = 'calce_match',
                status      = 'activo',
            ).first()

            if not original:
                return  # No hay asiento que revertir (match antiguo sin entrada)

            lineas = JournalEntryLine.query.filter_by(
                journal_entry_id=original.id
            ).all()

            lineas_reverso = [
                {
                    'account_code': l.account_code,
                    'description':  f'Reversión amarre #{match.id} — match anulado',
                    'debe':         l.haber,
                    'haber':        l.debe,
                    'currency':     l.currency,
                }
                for l in lineas
            ]

            entry_date = (
                match.created_at.date()
                if match.created_at else date.today()
            )

            JournalService.create_entry(
                entry_type  = 'calce_match_reverso',
                description = f'Reversión amarre #{match.id} — anulado',
                lines       = lineas_reverso,
                source_type = 'match',
                source_id   = match.id,
                entry_date  = entry_date,
                created_by  = user_id,
            )

        except Exception as exc:
            import logging
            logging.getLogger(__name__).error(
                f'[Accounting] Error revirtiendo asiento de amarre #{match.id}: {exc}'
            )

    @staticmethod
    def close_batch(batch_id, user_id):
        """
        Cerrar un batch (no se podrán hacer más cambios).
        Al cerrar se genera el asiento de diferencial cambiario en el Libro Diario (C-01).

        Args:
            batch_id: ID del batch
            user_id: ID del usuario

        Returns:
            tuple: (success, message)
        """
        try:
            batch = db.session.get(AccountingBatch, batch_id)
            if not batch:
                return False, 'Batch no encontrado'

            if batch.status == 'Cerrado':
                return False, 'El batch ya está cerrado'

            batch.status = 'Cerrado'
            batch.closed_at = now_peru()
            db.session.commit()

            # Registrar diferencial cambiario en el Libro Diario (C-01)
            AccountingService._create_journal_entry_for_batch(batch, user_id)

            return True, 'Batch cerrado exitosamente'

        except Exception as e:
            db.session.rollback()
            return False, f'Error al cerrar batch: {str(e)}'

    @staticmethod
    def get_profit_by_operation(fecha_inicio=None, fecha_fin=None):
        """
        Obtener utilidad por operación

        Returns:
            list: Lista de operaciones con su utilidad
        """
        # Subconsultas para obtener utilidades por compra y venta
        buy_profits = db.session.query(
            AccountingMatch.buy_operation_id.label('operation_id'),
            func.sum(AccountingMatch.profit_pen).label('profit')
        ).filter(
            AccountingMatch.status == 'Activo'
        ).group_by(AccountingMatch.buy_operation_id).subquery()

        sell_profits = db.session.query(
            AccountingMatch.sell_operation_id.label('operation_id'),
            func.sum(AccountingMatch.profit_pen).label('profit')
        ).filter(
            AccountingMatch.status == 'Activo'
        ).group_by(AccountingMatch.sell_operation_id).subquery()

        # Obtener operaciones con utilidades
        operations = db.session.query(
            Operation,
            func.coalesce(buy_profits.c.profit, 0).label('buy_profit'),
            func.coalesce(sell_profits.c.profit, 0).label('sell_profit')
        ).outerjoin(
            buy_profits, Operation.id == buy_profits.c.operation_id
        ).outerjoin(
            sell_profits, Operation.id == sell_profits.c.operation_id
        ).filter(
            Operation.status == 'Completada'
        )

        if fecha_inicio:
            if isinstance(fecha_inicio, str):
                fecha_inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
            operations = operations.filter(func.date(Operation.completed_at) >= fecha_inicio)

        if fecha_fin:
            if isinstance(fecha_fin, str):
                fecha_fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            operations = operations.filter(func.date(Operation.completed_at) <= fecha_fin)

        results = []
        for op, buy_profit, sell_profit in operations.all():
            total_profit = float(buy_profit) + float(sell_profit)
            if total_profit != 0:  # Solo mostrar operaciones con utilidad
                results.append({
                    'operation_id': op.operation_id,
                    'operation_type': op.operation_type,
                    'amount_usd': float(op.amount_usd),
                    'exchange_rate': float(op.exchange_rate),
                    'client_name': op.client.full_name if op.client else 'N/A',
                    'completed_at': op.completed_at.isoformat() if op.completed_at else None,
                    'profit_pen': total_profit
                })

        return results

    @staticmethod
    def get_profit_by_client(fecha_inicio=None, fecha_fin=None):
        """
        Obtener utilidad por cliente

        Returns:
            list: Lista de clientes con su utilidad total
        """
        # Obtener todos los matches activos con sus operaciones
        matches = AccountingMatch.query.filter(
            AccountingMatch.status == 'Activo'
        ).all()

        client_profits = {}

        for match in matches:
            # Filtrar por fechas si se especificaron
            if fecha_inicio or fecha_fin:
                match_date = match.created_at.date()
                if fecha_inicio:
                    if isinstance(fecha_inicio, str):
                        fecha_inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
                    if match_date < fecha_inicio:
                        continue
                if fecha_fin:
                    if isinstance(fecha_fin, str):
                        fecha_fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
                    if match_date > fecha_fin:
                        continue

            # Sumar utilidad al cliente de compra
            if match.buy_operation and match.buy_operation.client:
                client_id = match.buy_operation.client_id
                client_name = match.buy_operation.client.full_name or match.buy_operation.client.razon_social
                if client_id not in client_profits:
                    client_profits[client_id] = {
                        'client_name': client_name,
                        'profit_pen': 0,
                        'num_operations': 0
                    }
                client_profits[client_id]['profit_pen'] += float(match.profit_pen)
                client_profits[client_id]['num_operations'] += 1

            # Sumar utilidad al cliente de venta
            if match.sell_operation and match.sell_operation.client:
                client_id = match.sell_operation.client_id
                client_name = match.sell_operation.client.full_name or match.sell_operation.client.razon_social
                if client_id not in client_profits:
                    client_profits[client_id] = {
                        'client_name': client_name,
                        'profit_pen': 0,
                        'num_operations': 0
                    }
                # La utilidad ya se contó en la compra, solo incrementar el contador
                # client_profits[client_id]['profit_pen'] += float(match.profit_pen)
                client_profits[client_id]['num_operations'] += 1

        return list(client_profits.values())

    @staticmethod
    def get_all_batches(fecha_inicio=None, fecha_fin=None, status=None):
        """
        Obtener todos los batches

        Args:
            fecha_inicio: Fecha de inicio (opcional)
            fecha_fin: Fecha de fin (opcional)
            status: Estado del batch (opcional)

        Returns:
            list: Lista de batches
        """
        query = AccountingBatch.query

        if fecha_inicio:
            if isinstance(fecha_inicio, str):
                fecha_inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
            query = query.filter(AccountingBatch.netting_date >= fecha_inicio)

        if fecha_fin:
            if isinstance(fecha_fin, str):
                fecha_fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            query = query.filter(AccountingBatch.netting_date <= fecha_fin)

        if status:
            query = query.filter(AccountingBatch.status == status)

        return query.order_by(AccountingBatch.created_at.desc()).all()

    @staticmethod
    def get_all_matches(fecha_inicio=None, fecha_fin=None, batch_id=None, status='Activo'):
        """
        Obtener todos los matches

        Args:
            fecha_inicio: Fecha de inicio (opcional)
            fecha_fin: Fecha de fin (opcional)
            batch_id: ID del batch (opcional)
            status: Estado del match (opcional)

        Returns:
            list: Lista de matches
        """
        query = AccountingMatch.query.options(
            joinedload(AccountingMatch.buy_operation).joinedload(Operation.client),
            joinedload(AccountingMatch.sell_operation).joinedload(Operation.client),
        )

        if status:
            query = query.filter(AccountingMatch.status == status)

        if batch_id:
            query = query.filter(AccountingMatch.batch_id == batch_id)

        if fecha_inicio:
            if isinstance(fecha_inicio, str):
                fecha_inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
            query = query.filter(func.date(AccountingMatch.created_at) >= fecha_inicio)

        if fecha_fin:
            if isinstance(fecha_fin, str):
                fecha_fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            query = query.filter(func.date(AccountingMatch.created_at) <= fecha_fin)

        return query.order_by(AccountingMatch.created_at.desc()).all()
