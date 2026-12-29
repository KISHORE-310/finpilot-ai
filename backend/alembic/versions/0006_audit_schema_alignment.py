"""audit schema alignment: constraints, indexes, and column sizes

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-29 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        'ck_transactions_positive_amount',
        'transactions',
        'amount > 0',
    )
    op.create_index('ix_categories_user_type', 'categories', ['user_id', 'category_type'])
    op.alter_column(
        'recurring_transactions',
        'transaction_type',
        existing_type=sa.String(length=20),
        type_=sa.String(length=50),
        existing_nullable=False,
    )
    op.alter_column(
        'recurring_transactions',
        'frequency',
        existing_type=sa.String(length=20),
        type_=sa.String(length=50),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        'recurring_transactions',
        'frequency',
        existing_type=sa.String(length=50),
        type_=sa.String(length=20),
        existing_nullable=False,
    )
    op.alter_column(
        'recurring_transactions',
        'transaction_type',
        existing_type=sa.String(length=50),
        type_=sa.String(length=20),
        existing_nullable=False,
    )
    op.drop_index('ix_categories_user_type', table_name='categories')
    op.drop_constraint('ck_transactions_positive_amount', 'transactions', type_='check')
