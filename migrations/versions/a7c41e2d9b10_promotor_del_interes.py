"""promotor del interes (comision por promocion)

Revision ID: a7c41e2d9b10
Revises: d1303b2a170d
Create Date: 2026-11-24 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7c41e2d9b10'
down_revision = 'd1303b2a170d'
branch_labels = None
depends_on = None


def upgrade():
    # Quién trajo esta compra con su enlace (?ref=) aunque el comprador ya tuviera cuenta
    with op.batch_alter_table('intereses', schema=None) as batch_op:
        batch_op.add_column(sa.Column('promotor_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_intereses_promotor_id'), ['promotor_id'], unique=False)
        batch_op.create_foreign_key('fk_intereses_promotor_id_usuarios', 'usuarios', ['promotor_id'], ['id'])


def downgrade():
    with op.batch_alter_table('intereses', schema=None) as batch_op:
        batch_op.drop_constraint('fk_intereses_promotor_id_usuarios', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_intereses_promotor_id'))
        batch_op.drop_column('promotor_id')
