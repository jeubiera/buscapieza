"""seguridad de cuentas (sesiones, recuperar contraseña, 2FA) e indices

Revision ID: e9a3b7c1d2f6
Revises: c5e8f1a2b3d4
Create Date: 2026-11-24 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e9a3b7c1d2f6'
down_revision = 'c5e8f1a2b3d4'
branch_labels = None
depends_on = None

# (tabla, columna) muy consultadas que no tenían índice (PostgreSQL no indexa las llaves foráneas solo)
INDICES = [
    ('solicitudes', 'cliente_id'), ('solicitudes', 'estado'),
    ('solicitud_fotos', 'solicitud_id'),
    ('ofertas', 'solicitud_id'), ('ofertas', 'proveedor_id'), ('ofertas', 'estado'),
    ('transacciones', 'solicitud_id'), ('transacciones', 'publicacion_id'),
    ('transacciones', 'cliente_id'), ('transacciones', 'proveedor_id'),
    ('publicaciones', 'vendedor_id'), ('publicaciones', 'categoria_id'),
    ('publicacion_fotos', 'publicacion_id'),
    ('intereses', 'comprador_id'), ('intereses', 'estado'),
    ('propuestas', 'estado'),
    ('coincidencias', 'estado'),
    ('ratings', 'transaccion_id'), ('ratings', 'proveedor_id'),
    ('push_tokens', 'usuario_id'),
    ('destacados', 'estado'),
    ('envios', 'estado'),
]


def upgrade():
    with op.batch_alter_table('usuarios', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sesion_version', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('reset_hash', sa.String(length=256), nullable=True))
        batch_op.add_column(sa.Column('reset_expira', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('reset_intentos', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('totp_secreto', sa.String(length=300), nullable=True))
        batch_op.add_column(sa.Column('totp_activo', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('totp_respaldo', sa.Text(), nullable=True))

    for tabla, columna in INDICES:
        op.create_index(f'ix_{tabla}_{columna}', tabla, [columna], unique=False, if_not_exists=True)


def downgrade():
    for tabla, columna in INDICES:
        op.drop_index(f'ix_{tabla}_{columna}', table_name=tabla, if_exists=True)
    with op.batch_alter_table('usuarios', schema=None) as batch_op:
        for columna in ('totp_respaldo', 'totp_activo', 'totp_secreto', 'reset_intentos', 'reset_expira',
                        'reset_hash', 'sesion_version'):
            batch_op.drop_column(columna)
