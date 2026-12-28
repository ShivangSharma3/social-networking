import sqlalchemy as sa

from app.db.base import metadata

grants = sa.Table(
    "admin_grants",
    metadata,
    sa.Column("account_id", sa.ForeignKey("accounts.id"), primary_key=True),
)
roles = sa.Table(
    "account_roles",
    metadata,
    sa.Column(
        "account_id",
        sa.Uuid,
        sa.ForeignKey("accounts.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    sa.Column("role", sa.String(16), primary_key=True),
    sa.CheckConstraint(
        "role IN ('owner','moderator','auditor')", name="ck_account_roles_role"
    ),
)
sa.Index("ix_account_roles_role_account", roles.c.role, roles.c.account_id)

guard = sa.Table(
    "admin_policy_guard",
    metadata,
    sa.Column("id", sa.SmallInteger, primary_key=True, autoincrement=False),
    sa.Column("bootstrap_request_id", sa.Uuid),
    sa.Column("legacy_count", sa.Integer),
    sa.Column("activation_id", sa.Uuid),
    sa.CheckConstraint(
        "activation_id IS NULL OR bootstrap_request_id IS NOT NULL",
        name="ck_rbac_activation",
    ),
    sa.CheckConstraint(
        "(bootstrap_request_id IS NULL AND legacy_count IS NULL) OR (bootstrap_request_id IS NOT NULL AND legacy_count IS NOT NULL AND legacy_count >= 0)",
        name="ck_guard_bootstrap",
    ),
    sa.CheckConstraint("id = 1", name="ck_admin_policy_singleton"),
)

audit = sa.Table(
    "admin_events",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("subject", sa.String(255), nullable=False),
    sa.Column("event", sa.String(32), nullable=False),
    sa.Column("read_event_id", sa.Uuid),
    sa.Column("target_id", sa.Uuid),
    sa.Column("reason", sa.String(500)),
    # Historical actor and target IDs survive deletion. No FK to a mutable account.
    sa.Column("actor_account_id", sa.Uuid),
    sa.Column("request_id", sa.Uuid),
    sa.Column("action", sa.String(64)),
    sa.Column("outcome", sa.String(16)),
    sa.Column("previous_status", sa.String(20)),
    sa.Column("new_status", sa.String(20)),
    sa.Column("affected_role", sa.String(16)),
    sa.CheckConstraint(
        """(action IS NULL AND outcome IS NULL AND request_id IS NULL AND actor_account_id IS NULL
        AND previous_status IS NULL AND new_status IS NULL AND affected_role IS NULL)
        OR (action IS NOT NULL AND action ~ '^[a-z][a-z0-9_.]*$' AND request_id IS NOT NULL
        AND outcome IS NOT NULL AND outcome IN ('allowed','denied','missing','invalid','conflict'))""",
        name="ck_admin_event_shape",
    ),
    sa.CheckConstraint(
        """affected_role IN ('owner','moderator','auditor') AND
        previous_status IN ('active','suspended') AND new_status IN ('active','suspended')""",
        name="ck_admin_event_values",
    ),
    sa.CheckConstraint(
        """outcome IS DISTINCT FROM 'allowed' OR
        action NOT IN ('account.suspend','account.restore','role.grant','role.revoke','picture.remove')
        OR (target_id IS NOT NULL AND reason IS NOT NULL
        AND CASE WHEN action IN ('role.grant','role.revoke') THEN affected_role IS NOT NULL
        WHEN action='account.suspend' THEN previous_status IS NOT DISTINCT FROM 'active' AND new_status IS NOT DISTINCT FROM 'suspended'
        WHEN action='account.restore' THEN previous_status IS NOT DISTINCT FROM 'suspended' AND new_status IS NOT DISTINCT FROM 'active'
        ELSE true END)""",
        name="ck_admin_change_detail",
    ),
    sa.CheckConstraint(
        "reason IS NULL OR reason ~ '[^[:space:]]'", name="ck_admin_reason"
    ),
    sa.CheckConstraint(
        "event <> 'picture.remove.allowed' OR (reason IS NOT NULL AND target_id IS NOT NULL)",
        name="ck_admin_picture_removal",
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

sa.Index("ix_admin_events_time", audit.c.created_at, audit.c.id)
sa.Index(
    "ix_admin_events_target_time", audit.c.target_id, audit.c.created_at, audit.c.id
)
sa.Index(
    "ix_admin_events_request",
    audit.c.request_id,
    postgresql_where=audit.c.request_id.is_not(None),
)

sa.Index("ix_admin_events_action_time", audit.c.action, audit.c.created_at, audit.c.id)
