"""PostgreSQL admission, lease, and delivery state for direct child sessions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from psycopg import OperationalError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from personal_agent.plugins.subagent.subagent.contracts import (
    AcceptedActivation,
    ActivationLease,
    ChildActivation,
    ChildAdmissionUnknown,
    ChildSession,
    ActivationResult,
    PendingChildDelivery,
)
from personal_agent.infra.storage.postgres_common import PostgresStoreBase
from personal_agent.kernel.contracts.background import ParentTaskBinding


class PostgresContinuableAgentStore(PostgresStoreBase):
    def ensure_schema(self) -> None:
        if self._initialized:
            return
        with self._connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('continuable-agent-schema'))")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS child_agent_sessions (
                    child_ref TEXT PRIMARY KEY,
                    definition JSONB NOT NULL,
                    closed_at TIMESTAMPTZ
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS child_agent_activations (
                    activation_id TEXT PRIMARY KEY,
                    child_ref TEXT NOT NULL REFERENCES child_agent_sessions(child_ref),
                    sequence BIGSERIAL NOT NULL UNIQUE,
                    intent_digest TEXT NOT NULL,
                    definition JSONB NOT NULL,
                    admitted BOOLEAN,
                    available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    lease_until TIMESTAMPTZ,
                    interrupted BOOLEAN NOT NULL DEFAULT FALSE,
                    lease_version INTEGER NOT NULL DEFAULT 0,
                    result JSONB,
                    delivered_at TIMESTAMPTZ
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS child_agent_open_activations
                  ON child_agent_activations (child_ref, sequence)
                  WHERE result IS NULL
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS child_agent_pending_delivery
                  ON child_agent_activations (sequence)
                  WHERE result IS NOT NULL AND delivered_at IS NULL
                """
            )
        self._initialized = True

    def has_pending_work(self) -> bool:
        """A disabled provider can leave admissions, activations or deliveries behind."""
        with self._connect() as conn:
            if conn.execute("SELECT to_regclass('child_agent_activations')").fetchone()[0] is None:
                return False
            return conn.execute(
                "SELECT EXISTS (SELECT 1 FROM child_agent_activations "
                "WHERE admitted IS DISTINCT FROM FALSE AND delivered_at IS NULL)"
            ).fetchone()[0]

    def admit(
        self, activation: ChildActivation, *, start: bool, intent_digest: str,
        reserve: Callable[[ChildActivation], None] | None,
    ) -> AcceptedActivation:
        try:
            self.ensure_schema()
            self._register_intent(activation, start=start, intent_digest=intent_digest)
            admitted = self._admit_registered(activation.id, reserve)
        except OperationalError as exc:
            raise ChildAdmissionUnknown("子任务受理结果待对账。") from exc
        if not admitted:
            raise PermissionError("任务无法接纳新的激活，请检查名额、时限和写入授权。")
        return AcceptedActivation(activation.child_ref, activation.activation_ref)

    def _register_intent(self, activation: ChildActivation, *, start: bool, intent_digest: str) -> None:
        with self._connect(row_factory=dict_row) as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (f"child-activation:{activation.id}",),
            )
            existing = conn.execute(
                "SELECT child_ref, intent_digest FROM child_agent_activations WHERE activation_id = %s",
                (activation.id,),
            ).fetchone()
            if existing is not None:
                if existing["intent_digest"] != intent_digest:
                    raise ValueError("该动作标识已经用于另一条子 Agent 请求。")
                return
            if start:
                conn.execute(
                    "INSERT INTO child_agent_sessions (child_ref, definition) VALUES (%s, %s)",
                    (activation.child_ref, Jsonb(activation.session.model_dump(mode="json"))),
                )
            else:
                row = conn.execute(
                    "SELECT definition, closed_at FROM child_agent_sessions WHERE child_ref = %s FOR UPDATE",
                    (activation.child_ref,),
                ).fetchone()
                session = _owned_session(row, activation.parent)
                if session.creator != activation.parent and session.output_paths:
                    raise PermissionError("跨任务不能继承文件写入权限")
                if conn.execute(
                    """SELECT 1 FROM child_agent_activations WHERE child_ref = %s
                       AND definition->'parent' <> %s AND admitted IS DISTINCT FROM FALSE
                       AND delivered_at IS NULL""",
                    (activation.child_ref, Jsonb(activation.parent.model_dump(mode="json"))),
                ).fetchone():
                    raise PermissionError("子会话尚有其他父任务未完成的工作")
                if session != activation.session:
                    raise PermissionError("子 Agent 会话的授权范围已变更。")
                if row["closed_at"] is not None:
                    raise PermissionError("子 Agent 会话已关闭。")
            conn.execute(
                """
                INSERT INTO child_agent_activations (activation_id, child_ref, intent_digest, definition)
                VALUES (%s, %s, %s, %s)
                """,
                (
                    activation.id, activation.child_ref, intent_digest,
                    Jsonb(activation.model_dump(mode="json")),
                ),
            )

    def _admit_registered(self, activation_id: str, reserve: Callable[[ChildActivation], None] | None) -> bool:
        with self._connect(row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT definition, admitted FROM child_agent_activations WHERE activation_id = %s FOR UPDATE",
                (activation_id,),
            ).fetchone()
            if row["admitted"] is not None:
                return row["admitted"]
            activation = ChildActivation.model_validate(row["definition"])
            admitted = True
            if reserve is not None:
                try:
                    reserve(activation)
                except PermissionError:
                    admitted = False
            conn.execute("UPDATE child_agent_activations SET admitted = %s WHERE activation_id = %s",
                         (admitted, activation_id))
            return admitted

    def recover_admissions(self, reserve: Callable[[ChildActivation], None] | None) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute("SELECT activation_id FROM child_agent_activations WHERE admitted IS NULL "
                                "ORDER BY sequence LIMIT 32").fetchall()
        for (activation_id,) in rows:
            self._admit_registered(activation_id, reserve)

    def members(self, parent: ParentTaskBinding) -> tuple[ChildSession, ...]:
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT child.definition FROM child_agent_sessions AS child
                   WHERE child.closed_at IS NULL AND child.definition->'creator'->'principal' = %s
                     AND child.definition->'creator'->>'session_id' = %s
                     AND child.definition->>'protocol' = 'local'
                     AND EXISTS (SELECT 1 FROM child_agent_activations AS work
                                 WHERE work.child_ref = child.child_ref AND work.admitted)
                   ORDER BY child.child_ref""", (Jsonb(parent.principal.model_dump(mode="json")), parent.session_id))
            return tuple(ChildSession.model_validate(row[0]) for row in rows)

    def require_child(self, parent: ParentTaskBinding, child_ref: str) -> ChildSession:
        self.ensure_schema()
        with self._connect(row_factory=dict_row) as conn:
            row = conn.execute(
                """SELECT definition FROM child_agent_sessions AS child WHERE child_ref = %s
                AND EXISTS (SELECT 1 FROM child_agent_activations AS work
                            WHERE work.child_ref = child.child_ref AND work.admitted)""",
                (child_ref,),
            ).fetchone()
        return _owned_session(row, parent)

    def close(self, parent: ParentTaskBinding, child_ref: str) -> None:
        self.ensure_schema()
        with self._connect(row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT definition, closed_at FROM child_agent_sessions WHERE child_ref = %s FOR UPDATE",
                (child_ref,),
            ).fetchone()
            _owned_session(row, parent)
            if row["closed_at"] is not None:
                return
            conn.execute(
                "UPDATE child_agent_sessions SET closed_at = NOW() WHERE child_ref = %s",
                (child_ref,),
            )
            conn.execute(
                """
                UPDATE child_agent_activations SET available_at = NOW()
                WHERE child_ref = %s AND result IS NULL AND lease_until IS NULL
                """,
                (child_ref,),
            )

    def interrupt(self, parent: ParentTaskBinding, child_ref: str) -> bool:
        self.ensure_schema()
        with self._connect(row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT definition FROM child_agent_sessions WHERE child_ref = %s FOR UPDATE", (child_ref,),
            ).fetchone()
            _owned_session(row, parent)
            result = conn.execute(
                """UPDATE child_agent_activations SET interrupted = TRUE, available_at = NOW()
                   WHERE child_ref = %s AND definition->'parent' = %s AND admitted AND result IS NULL""",
                (child_ref, Jsonb(parent.model_dump(mode="json"))),
            )
            return result.rowcount > 0

    def stopping(self, activation: ChildActivation) -> bool:
        self.ensure_schema()
        with self._connect(row_factory=dict_row) as conn:
            row = conn.execute(
                """SELECT child.closed_at IS NOT NULL OR work.interrupted AS stopping
                   FROM child_agent_sessions child JOIN child_agent_activations work USING (child_ref)
                   WHERE child.child_ref = %s AND work.activation_id = %s""",
                (activation.child_ref, activation.id),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown activation {activation.id!r}")
        return row["stopping"]

    def claim(self, *, lease_seconds: float) -> ActivationLease | None:
        self.ensure_schema()
        with self._connect(row_factory=dict_row) as conn:
            row = conn.execute(
                """
                WITH eligible AS (
                    SELECT work.activation_id
                    FROM child_agent_activations AS work
                    WHERE work.admitted AND work.result IS NULL AND work.available_at <= NOW()
                      AND (work.lease_until IS NULL OR work.lease_until <= NOW())
                      AND NOT EXISTS (
                          SELECT 1 FROM child_agent_activations AS prior
                          WHERE prior.child_ref = work.child_ref
                            AND prior.sequence < work.sequence AND prior.result IS NULL
                            AND prior.admitted IS DISTINCT FROM FALSE
                      )
                    ORDER BY work.sequence
                    LIMIT 1 FOR UPDATE OF work SKIP LOCKED
                )
                UPDATE child_agent_activations AS work
                SET lease_until = NOW() + %s * INTERVAL '1 second',
                    lease_version = work.lease_version + 1
                FROM eligible
                WHERE work.activation_id = eligible.activation_id
                RETURNING work.definition, work.lease_version
                """,
                (lease_seconds,),
            ).fetchone()
        if row is None:
            return None
        return ActivationLease(ChildActivation.model_validate(row["definition"]), row["lease_version"])

    def renew(self, lease: ActivationLease, *, lease_seconds: float) -> bool:
        with self._connect() as conn:
            changed = conn.execute(
                """
                UPDATE child_agent_activations
                SET lease_until = NOW() + %s * INTERVAL '1 second'
                WHERE activation_id = %s AND lease_version = %s
                  AND result IS NULL AND lease_until > NOW()
                """,
                (lease_seconds, lease.activation.id, lease.version),
            ).rowcount
        return changed == 1

    def postpone(self, lease: ActivationLease, *, delay_seconds: float) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE child_agent_activations
                SET available_at = NOW() + %s * INTERVAL '1 second', lease_until = NULL
                WHERE activation_id = %s AND lease_version = %s
                  AND result IS NULL AND lease_until > NOW()
                """,
                (delay_seconds, lease.activation.id, lease.version),
            )

    def finish(self, lease: ActivationLease, result: ActivationResult) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE child_agent_activations SET result = %s, lease_until = NULL
                WHERE activation_id = %s AND lease_version = %s
                  AND result IS NULL AND lease_until > NOW()
                """,
                (Jsonb(result.model_dump(mode="json")), lease.activation.id, lease.version),
            )

    def pending_deliveries(self, *, limit: int) -> tuple[PendingChildDelivery, ...]:
        self.ensure_schema()
        with self._connect(row_factory=dict_row) as conn:
            rows = conn.execute(
                """
                SELECT definition, result, sequence FROM child_agent_activations
                WHERE result IS NOT NULL AND delivered_at IS NULL
                ORDER BY sequence LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return tuple(
            PendingChildDelivery(
                ChildActivation.model_validate(row["definition"]),
                ActivationResult.model_validate(row["result"]),
                row["sequence"],
            )
            for row in rows
        )

    def acknowledge_delivery(self, activation_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE child_agent_activations SET delivered_at = NOW()
                WHERE activation_id = %s AND delivered_at IS NULL AND result IS NOT NULL
                """,
                (activation_id,),
            )


def _owned_session(row: dict[str, Any] | None, parent: ParentTaskBinding) -> ChildSession:
    if row is not None:
        session = ChildSession.model_validate(row["definition"])
        session.require_owner(parent)
        return session
    raise PermissionError("当前父任务无权访问该子 Agent 会话。")
