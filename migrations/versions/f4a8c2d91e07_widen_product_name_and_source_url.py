"""widen product name and source product url columns

Revision ID: f4a8c2d91e07
Revises: c0e0aaa9b6d3
Create Date: 2026-12-19 11:36:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f4a8c2d91e07'
down_revision = 'c0e0aaa9b6d3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('product', schema=None) as batch_op:
        batch_op.alter_column(
            'name',
            existing_type=sa.String(length=200),
            type_=sa.String(length=500),
            existing_nullable=False,
        )
        batch_op.alter_column(
            'source_product_url',
            existing_type=sa.String(length=500),
            type_=sa.Text(),
            existing_nullable=True,
        )

    with op.batch_alter_table('order_item', schema=None) as batch_op:
        batch_op.alter_column(
            'product_name',
            existing_type=sa.String(length=200),
            type_=sa.String(length=500),
            existing_nullable=False,
        )

    with op.batch_alter_table('order_fulfillment', schema=None) as batch_op:
        batch_op.alter_column(
            'product_name',
            existing_type=sa.String(length=200),
            type_=sa.String(length=500),
            existing_nullable=True,
        )
        batch_op.alter_column(
            'supplier_product_url',
            existing_type=sa.String(length=500),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade():
    with op.batch_alter_table('order_fulfillment', schema=None) as batch_op:
        batch_op.alter_column(
            'supplier_product_url',
            existing_type=sa.Text(),
            type_=sa.String(length=500),
            existing_nullable=True,
        )
        batch_op.alter_column(
            'product_name',
            existing_type=sa.String(length=500),
            type_=sa.String(length=200),
            existing_nullable=True,
        )

    with op.batch_alter_table('order_item', schema=None) as batch_op:
        batch_op.alter_column(
            'product_name',
            existing_type=sa.String(length=500),
            type_=sa.String(length=200),
            existing_nullable=False,
        )

    with op.batch_alter_table('product', schema=None) as batch_op:
        batch_op.alter_column(
            'source_product_url',
            existing_type=sa.Text(),
            type_=sa.String(length=500),
            existing_nullable=True,
        )
        batch_op.alter_column(
            'name',
            existing_type=sa.String(length=500),
            type_=sa.String(length=200),
            existing_nullable=False,
        )
