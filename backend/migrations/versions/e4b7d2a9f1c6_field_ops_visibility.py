"""field ops visibility: session revocation, last seen, check-ins,
assignment history, notifications

Revision ID: e4b7d2a9f1c6
Revises: d2f6a9c1e753
Create Date: 2026-12-07 00:00:00.000000

- `agent.token_version` — carried in every JWT as `tv`; bumping it revokes
  every outstanding token for that account (suspension, "sign out
  everywhere").
- `agent.last_seen_at` — last authenticated request.
- `agent_check_in` — election-day milestones + the pre-election practice
  upload.
- `assignment_log` — history of every station/position/campaign-manager
  change to a field agent.
- `notification` — in-app alerts for aspirants and campaign managers.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'e4b7d2a9f1c6'
down_revision = 'd2f6a9c1e753'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('agent', schema=None) as batch_op:
        batch_op.add_column(sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        'agent_check_in',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('agent_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('station_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('latitude', sa.Float(), nullable=True),
        sa.Column('longitude', sa.Float(), nullable=True),
        sa.Column('accuracy_m', sa.Float(), nullable=True),
        sa.Column('passed', sa.Boolean(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['agent_id'], ['agent.id']),
        sa.ForeignKeyConstraint(['station_id'], ['polling_station.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_check_in_agent_id', 'agent_check_in', ['agent_id'])

    op.create_table(
        'assignment_log',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('agent_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('actor_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('old_station_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('new_station_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('old_position_ids', sa.JSON(), nullable=True),
        sa.Column('new_position_ids', sa.JSON(), nullable=True),
        sa.Column('old_campaign_manager_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('new_campaign_manager_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['agent_id'], ['agent.id']),
        sa.ForeignKeyConstraint(['actor_id'], ['agent.id']),
        sa.ForeignKeyConstraint(['old_station_id'], ['polling_station.id']),
        sa.ForeignKeyConstraint(['new_station_id'], ['polling_station.id']),
        sa.ForeignKeyConstraint(['old_campaign_manager_id'], ['agent.id']),
        sa.ForeignKeyConstraint(['new_campaign_manager_id'], ['agent.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_assignment_log_agent_id', 'assignment_log', ['agent_id'])

    op.create_table(
        'notification',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('recipient_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('body', sa.Text(), nullable=True),
        sa.Column('submission_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('subject_agent_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['recipient_id'], ['agent.id']),
        sa.ForeignKeyConstraint(['submission_id'], ['form_submission.id']),
        sa.ForeignKeyConstraint(['subject_agent_id'], ['agent.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_notification_recipient_id', 'notification', ['recipient_id'])

    # Coverage queries group submissions by (station, position); without this
    # every map render is a sequential scan of form_submission.
    op.create_index('ix_form_submission_station_position', 'form_submission', ['station_id', 'position_id'])


def downgrade():
    op.drop_index('ix_form_submission_station_position', table_name='form_submission')
    op.drop_index('ix_notification_recipient_id', table_name='notification')
    op.drop_table('notification')
    op.drop_index('ix_assignment_log_agent_id', table_name='assignment_log')
    op.drop_table('assignment_log')
    op.drop_index('ix_agent_check_in_agent_id', table_name='agent_check_in')
    op.drop_table('agent_check_in')
    with op.batch_alter_table('agent', schema=None) as batch_op:
        batch_op.drop_column('last_seen_at')
        batch_op.drop_column('token_version')
