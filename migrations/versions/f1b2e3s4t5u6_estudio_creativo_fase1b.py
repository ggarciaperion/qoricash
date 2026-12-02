"""Estudio Creativo Fase 1B: creative_projects + content_proposals new columns

Revision ID: f1b2e3s4t5u6
Revises: b2o3t4p5a6u7
Create Date: 2026-11-27

Changes:
- Create table: creative_projects
- Add columns to content_proposals: proyecto_id, pilar, red_social, formato, nodo_origen
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = 'f1b2e3s4t5u6'
down_revision = 'b2o3t4p5a6u7'
branch_labels = None
depends_on = None


def upgrade():
    # ── Tabla creative_projects ───────────────────────────────────────────────
    from sqlalchemy import inspect as sa_inspect
    conn = op.get_bind()
    if 'creative_projects' not in sa_inspect(conn).get_table_names():
        op.create_table(
            'creative_projects',
            sa.Column('id',               sa.Integer(),     primary_key=True),
            sa.Column('nombre',           sa.String(300),   nullable=False),
            sa.Column('objetivo',         sa.Text(),        nullable=True),
            sa.Column('pilar',            sa.String(50),    nullable=True),
            sa.Column('estado',           sa.String(30),    nullable=True, server_default='en_desarrollo'),
            sa.Column('plantilla_origen', sa.String(100),   nullable=True),
            sa.Column('canvas_data',      sa.JSON(),        nullable=True),
            sa.Column('contexto',         sa.Text(),        nullable=True, server_default=''),
            sa.Column('conversaciones',   sa.JSON(),        nullable=True),
            sa.Column('resultados_hist',  sa.JSON(),        nullable=True),
            sa.Column('version',          sa.Integer(),     nullable=True, server_default='1'),
            sa.Column('created_by',       sa.Integer(),     sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('created_at',       sa.DateTime(),    nullable=True),
            sa.Column('updated_at',       sa.DateTime(),    nullable=True),
        )
        op.create_index('ix_creative_projects_estado',    'creative_projects', ['estado'])
        op.create_index('ix_creative_projects_created_by','creative_projects', ['created_by'])
        op.create_index('ix_creative_projects_pilar',     'creative_projects', ['pilar'])

    # ── Nuevas columnas en content_proposals ──────────────────────────────────
    existing_cols = [c['name'] for c in sa_inspect(conn).get_columns('content_proposals')]
    with op.batch_alter_table('content_proposals') as batch_op:
        if 'proyecto_id' not in existing_cols:
            batch_op.add_column(sa.Column('proyecto_id', sa.Integer(), sa.ForeignKey('creative_projects.id', ondelete='SET NULL'), nullable=True))
        if 'pilar' not in existing_cols:
            batch_op.add_column(sa.Column('pilar',       sa.String(50),  nullable=True))
        if 'red_social' not in existing_cols:
            batch_op.add_column(sa.Column('red_social',  sa.String(30),  nullable=True))
        if 'formato' not in existing_cols:
            batch_op.add_column(sa.Column('formato',     sa.String(30),  nullable=True))
        if 'nodo_origen' not in existing_cols:
            batch_op.add_column(sa.Column('nodo_origen', sa.String(50),  nullable=True))

    existing_idx = [i['name'] for i in sa_inspect(conn).get_indexes('content_proposals')]
    if 'ix_content_proposals_proyecto_id' not in existing_idx:
        op.create_index('ix_content_proposals_proyecto_id', 'content_proposals', ['proyecto_id'])
    if 'ix_content_proposals_pilar' not in existing_idx:
        op.create_index('ix_content_proposals_pilar',       'content_proposals', ['pilar'])


def downgrade():
    op.drop_index('ix_content_proposals_pilar',       'content_proposals')
    op.drop_index('ix_content_proposals_proyecto_id', 'content_proposals')

    with op.batch_alter_table('content_proposals') as batch_op:
        batch_op.drop_column('nodo_origen')
        batch_op.drop_column('formato')
        batch_op.drop_column('red_social')
        batch_op.drop_column('pilar')
        batch_op.drop_column('proyecto_id')

    op.drop_index('ix_creative_projects_pilar',      'creative_projects')
    op.drop_index('ix_creative_projects_created_by', 'creative_projects')
    op.drop_index('ix_creative_projects_estado',     'creative_projects')
    op.drop_table('creative_projects')
