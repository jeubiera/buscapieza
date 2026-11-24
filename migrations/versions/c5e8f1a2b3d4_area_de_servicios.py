"""area de servicios (profesionales, solicitudes, cotizaciones)

Revision ID: c5e8f1a2b3d4
Revises: a7c41e2d9b10
Create Date: 2026-11-24 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c5e8f1a2b3d4'
down_revision = 'a7c41e2d9b10'
branch_labels = None
depends_on = None

ENUMS = ('estado_profesional', 'tipo_documento_profesional', 'estado_servicio', 'estado_cotizacion')


def upgrade():
    op.create_table('especialidades',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('nombre', sa.String(length=80), nullable=False),
        sa.Column('icono', sa.String(length=10), nullable=True),
        sa.Column('pide_colegiatura', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('activa', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('orden', sa.Integer(), nullable=False, server_default='0'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('nombre'),
    )
    op.create_table('profesionales',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('usuario_id', sa.Integer(), nullable=False),
        sa.Column('descripcion', sa.Text(), nullable=True),
        sa.Column('experiencia', sa.Integer(), nullable=True),
        sa.Column('colegiatura', sa.String(length=40), nullable=True),
        sa.Column('estado', sa.Enum('pendiente', 'verificado', 'rechazado', 'suspendido',
                                    name='estado_profesional'), nullable=False),
        sa.Column('motivo', sa.Text(), nullable=True),
        sa.Column('verificado_en', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usuario_id'),
    )
    op.create_index('ix_profesionales_estado', 'profesionales', ['estado'])
    op.create_table('profesional_especialidades',
        sa.Column('profesional_id', sa.Integer(), nullable=False),
        sa.Column('especialidad_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['profesional_id'], ['profesionales.id']),
        sa.ForeignKeyConstraint(['especialidad_id'], ['especialidades.id']),
        sa.PrimaryKeyConstraint('profesional_id', 'especialidad_id'),
    )
    op.create_table('profesional_provincias',
        sa.Column('profesional_id', sa.Integer(), nullable=False),
        sa.Column('provincia_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['profesional_id'], ['profesionales.id']),
        sa.ForeignKeyConstraint(['provincia_id'], ['provincias.id']),
        sa.PrimaryKeyConstraint('profesional_id', 'provincia_id'),
    )
    op.create_table('documentos_profesional',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('profesional_id', sa.Integer(), nullable=False),
        sa.Column('tipo', sa.Enum('cedula', 'antecedentes', 'certificado', 'colegiatura', 'trabajo',
                                  name='tipo_documento_profesional'), nullable=False),
        sa.Column('url', sa.String(length=500), nullable=True),
        sa.Column('referencia', sa.String(length=300), nullable=False),
        sa.Column('nombre', sa.String(length=200), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['profesional_id'], ['profesionales.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_documentos_profesional_profesional_id', 'documentos_profesional', ['profesional_id'])
    op.create_table('solicitudes_servicio',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('codigo', sa.String(length=20), nullable=True),
        sa.Column('cliente_id', sa.Integer(), nullable=False),
        sa.Column('especialidad_id', sa.Integer(), nullable=False),
        sa.Column('provincia_id', sa.Integer(), nullable=True),
        sa.Column('sector', sa.String(length=120), nullable=True),
        sa.Column('direccion', sa.String(length=300), nullable=True),
        sa.Column('titulo', sa.String(length=200), nullable=False),
        sa.Column('descripcion', sa.Text(), nullable=False),
        sa.Column('urgencia', sa.String(length=20), nullable=False, server_default='normal'),
        sa.Column('cuando', sa.String(length=120), nullable=True),
        sa.Column('estado', sa.Enum('pendiente', 'asignada', 'cotizada', 'aceptada', 'en_curso', 'terminada',
                                    'reclamada', 'completada', 'cancelada', name='estado_servicio'), nullable=False),
        sa.Column('profesional_id', sa.Integer(), nullable=True),
        sa.Column('notas_admin', sa.Text(), nullable=True),
        sa.Column('terminado_en', sa.DateTime(), nullable=True),
        sa.Column('nota_profesional', sa.String(length=500), nullable=True),
        sa.Column('completado_en', sa.DateTime(), nullable=True),
        sa.Column('confirmado_por', sa.String(length=20), nullable=True),
        sa.Column('reclamo', sa.Text(), nullable=True),
        sa.Column('reclamado_en', sa.DateTime(), nullable=True),
        sa.Column('resolucion', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['cliente_id'], ['usuarios.id']),
        sa.ForeignKeyConstraint(['especialidad_id'], ['especialidades.id']),
        sa.ForeignKeyConstraint(['provincia_id'], ['provincias.id']),
        sa.ForeignKeyConstraint(['profesional_id'], ['profesionales.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_solicitudes_servicio_codigo', 'solicitudes_servicio', ['codigo'], unique=True)
    op.create_index('ix_solicitudes_servicio_cliente_id', 'solicitudes_servicio', ['cliente_id'])
    op.create_index('ix_solicitudes_servicio_estado', 'solicitudes_servicio', ['estado'])
    op.create_index('ix_solicitudes_servicio_profesional_id', 'solicitudes_servicio', ['profesional_id'])
    op.create_table('servicio_fotos',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('servicio_id', sa.Integer(), nullable=False),
        sa.Column('url', sa.String(length=500), nullable=False),
        sa.Column('public_id', sa.String(length=200), nullable=True),
        sa.Column('orden', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['servicio_id'], ['solicitudes_servicio.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_servicio_fotos_servicio_id', 'servicio_fotos', ['servicio_id'])
    op.create_table('cotizaciones_servicio',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('servicio_id', sa.Integer(), nullable=False),
        sa.Column('profesional_id', sa.Integer(), nullable=False),
        sa.Column('mano_obra', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('alcance', sa.Text(), nullable=False),
        sa.Column('duracion', sa.String(length=100), nullable=True),
        sa.Column('materiales', sa.Text(), nullable=True),
        sa.Column('estado', sa.Enum('nueva', 'enviada', 'aceptada', 'rechazada', 'retirada',
                                    name='estado_cotizacion'), nullable=False),
        sa.Column('porcentaje', sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column('precio_mano_obra', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('ofrece_materiales', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('costo_materiales', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('precio_materiales', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('nota_cliente', sa.Text(), nullable=True),
        sa.Column('con_materiales', sa.Boolean(), nullable=True),
        sa.Column('motivo_rechazo', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('enviada_en', sa.DateTime(), nullable=True),
        sa.Column('respondida_en', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['servicio_id'], ['solicitudes_servicio.id']),
        sa.ForeignKeyConstraint(['profesional_id'], ['profesionales.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_cotizaciones_servicio_servicio_id', 'cotizaciones_servicio', ['servicio_id'])
    op.create_index('ix_cotizaciones_servicio_estado', 'cotizaciones_servicio', ['estado'])

    with op.batch_alter_table('transacciones', schema=None) as batch_op:
        batch_op.add_column(sa.Column('servicio_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('costo_materiales', sa.Numeric(precision=12, scale=2),
                                      nullable=False, server_default='0'))
        batch_op.create_index('ix_transacciones_servicio_id', ['servicio_id'])
        batch_op.create_foreign_key('fk_transacciones_servicio_id', 'solicitudes_servicio',
                                    ['servicio_id'], ['id'])


def downgrade():
    with op.batch_alter_table('transacciones', schema=None) as batch_op:
        batch_op.drop_constraint('fk_transacciones_servicio_id', type_='foreignkey')
        batch_op.drop_index('ix_transacciones_servicio_id')
        batch_op.drop_column('costo_materiales')
        batch_op.drop_column('servicio_id')
    op.drop_table('cotizaciones_servicio')
    op.drop_table('servicio_fotos')
    op.drop_table('solicitudes_servicio')
    op.drop_table('documentos_profesional')
    op.drop_table('profesional_provincias')
    op.drop_table('profesional_especialidades')
    op.drop_table('profesionales')
    op.drop_table('especialidades')
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        for nombre in ENUMS:
            op.execute(f'DROP TYPE IF EXISTS {nombre}')
