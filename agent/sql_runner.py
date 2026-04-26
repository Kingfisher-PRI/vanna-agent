"""
安全的 PostgreSQL Runner — 在每次查询前设置 statement_timeout。
"""

from vanna.integrations.postgres.sql_runner import PostgresRunner
from vanna.capabilities.sql_runner import RunSqlToolArgs
from vanna.core.tool import ToolContext
import pandas as pd


class SafePostgresRunner(PostgresRunner):
    """PostgresRunner 子类，每次查询前设置 statement_timeout 防止长查询卡死。"""

    def __init__(self, query_timeout_ms: int = 30000, **kwargs):
        super().__init__(**kwargs)
        self.query_timeout_ms = query_timeout_ms

    async def run_sql(self, args: RunSqlToolArgs, context: ToolContext) -> pd.DataFrame:
        if self.connection_string:
            conn = self.psycopg2.connect(self.connection_string)
        else:
            conn = self.psycopg2.connect(**self.connection_params)

        cursor = conn.cursor(cursor_factory=self.psycopg2.extras.RealDictCursor)

        try:
            # 设置本次查询的超时
            cursor.execute(
                "SET LOCAL statement_timeout TO %s",
                (f"{self.query_timeout_ms}ms",),
            )

            cursor.execute(args.sql)

            query_type = args.sql.strip().upper().split()[0]

            if query_type == "SELECT":
                rows = cursor.fetchall()
                if not rows:
                    return pd.DataFrame()
                results_data = [dict(row) for row in rows]
                return pd.DataFrame(results_data)
            else:
                conn.commit()
                rows_affected = cursor.rowcount
                return pd.DataFrame({"rows_affected": [rows_affected]})

        finally:
            cursor.close()
            conn.close()
