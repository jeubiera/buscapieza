"""ciudad / municipio del profesional (para filtrar en el admin)

Revision ID: f2b6d8e4a1c3
Revises: e9a3b7c1d2f6
Create Date: 2026-11-25 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f2b6d8e4a1c3'
down_revision = 'e9a3b7c1d2f6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('profesionales', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ciudad', sa.String(length=80), nullable=True))
        batch_op.create_index('ix_profesionales_ciudad', ['ciudad'], unique=False)


def downgrade():
    with op.batch_alter_table('profesionales', schema=None) as batch_op:
        batch_op.drop_index('ix_profesionales_ciudad')
        batch_op.drop_column('ciudad')
