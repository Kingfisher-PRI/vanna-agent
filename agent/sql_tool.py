"""
自定义 RunSqlTool — SQL 安全校验 + 智能结果截断 + 错误自修复支持。

安全护栏：
- sqlglot 解析：只允许单条 SELECT，拒绝多语句和 DML/DDL
- 自动追加 LIMIT（检测到没 LIMIT 时）
- 结果截断：≤50行完整发，>50行发前20+后5+describe摘要
"""

from typing import Any, Dict, List, Optional, Type, cast
import uuid

import sqlglot
from sqlglot import exp

from vanna.core.tool import Tool, ToolContext, ToolResult
from vanna.components import (
    UiComponent,
    DataFrameComponent,
    NotificationComponent,
    ComponentType,
    SimpleTextComponent,
)
from vanna.capabilities.sql_runner import SqlRunner, RunSqlToolArgs
from vanna.capabilities.file_system import FileSystem
from vanna.integrations.local import LocalFileSystem

# 结果截断参数
FULL_RESULT_THRESHOLD = 50  # ≤50行完整发送给 LLM
HEAD_ROWS = 20
TAIL_ROWS = 5

# 默认 LIMIT
DEFAULT_MAX_LIMIT = 1000


class SmartRunSqlTool(Tool[RunSqlToolArgs]):
    """SQL 执行工具，带安全校验和智能截断。"""

    def __init__(
        self,
        sql_runner: SqlRunner,
        file_system: Optional[FileSystem] = None,
        max_limit: int = DEFAULT_MAX_LIMIT,
    ):
        self.sql_runner = sql_runner
        self.file_system = file_system or LocalFileSystem()
        self.max_limit = max_limit

    @property
    def name(self) -> str:
        return "run_sql"

    @property
    def description(self) -> str:
        return "Execute SQL queries against the configured database"

    def get_args_schema(self) -> Type[RunSqlToolArgs]:
        return RunSqlToolArgs

    def _validate_sql(self, sql: str) -> tuple[bool, str]:
        """用 sqlglot 校验 SQL：只允许单条 SELECT。"""
        try:
            statements = sqlglot.parse(sql)
        except sqlglot.errors.ParseError as e:
            return False, f"SQL 解析失败: {e}"

        # 去掉空语句（纯注释等）
        real_stmts = [s for s in statements if s is not None]
        if len(real_stmts) == 0:
            return False, "SQL 为空或只包含注释。"
        if len(real_stmts) > 1:
            return False, "只允许执行单条 SQL 语句，不支持多语句执行。"

        stmt = real_stmts[0]
        if not isinstance(stmt, exp.Select):
            return False, f"只允许 SELECT 查询，不允许 {type(stmt).__name__} 操作。"

        return True, ""

    def _enforce_limit(self, sql: str) -> str:
        """检测 SQL 是否有 LIMIT，没有则自动追加。"""
        try:
            parsed = sqlglot.parse_one(sql)
            if isinstance(parsed, exp.Select) and not parsed.args.get("limit"):
                # 追加 LIMIT
                return f"{sql.rstrip(';')} LIMIT {self.max_limit}"
        except sqlglot.errors.ParseError:
            pass
        return sql

    def _format_result_for_llm(self, df, csv_content: str, row_count: int, columns: list) -> str:
        """根据行数智能截断，返回给 LLM 的预览文本。"""
        if row_count <= FULL_RESULT_THRESHOLD:
            return csv_content

        # 行数超过阈值：前 N 行 + 后 M 行 + 统计摘要
        head_df = df.head(HEAD_ROWS)
        tail_df = df.tail(TAIL_ROWS)

        head_csv = head_df.to_csv(index=False)
        tail_csv = tail_df.to_csv(index=False)

        # 统计摘要（处理数值和分类列）
        try:
            describe_str = df.describe(include="all").to_string()
        except Exception:
            describe_str = "(统计摘要生成失败)"

        return (
            f"(已截断：共 {row_count} 行 × {len(columns)} 列，"
            f"以下为前 {HEAD_ROWS} 行 + 后 {TAIL_ROWS} 行 + 统计摘要)\n\n"
            f"== 前 {HEAD_ROWS} 行 ==\n{head_csv}\n\n"
            f"== 后 {TAIL_ROWS} 行 ==\n{tail_csv}\n\n"
            f"== 统计摘要 ==\n{describe_str}"
        )

    async def execute(self, context: ToolContext, args: RunSqlToolArgs) -> ToolResult:
        # ---- 安全校验 ----
        valid, err_msg = self._validate_sql(args.sql)
        if not valid:
            return ToolResult(
                success=False,
                result_for_llm=err_msg,
                ui_component=UiComponent(
                    rich_component=NotificationComponent(
                        type=ComponentType.NOTIFICATION,
                        level="error",
                        message=err_msg,
                    ),
                    simple_component=SimpleTextComponent(text=err_msg),
                ),
                error=err_msg,
                metadata={"error_type": "sql_validation_error"},
            )

        # ---- 自动追加 LIMIT ----
        safe_sql = self._enforce_limit(args.sql)

        # ---- 覆盖 args 中的 SQL ----
        args.sql = safe_sql

        try:
            df = await self.sql_runner.run_sql(args, context)
            query_type = "SELECT"  # 校验已确保只有 SELECT

            if df.empty:
                result = "Query executed successfully. No rows returned."
                ui_component = UiComponent(
                    rich_component=DataFrameComponent(
                        rows=[], columns=[], title="Query Results",
                        description="No rows returned",
                    ),
                    simple_component=SimpleTextComponent(text=result),
                )
                metadata = {"row_count": 0, "columns": [], "query_type": query_type, "results": []}
            else:
                results_data = df.to_dict("records")
                columns = df.columns.tolist()
                row_count = len(df)

                # 完整 CSV 写入磁盘
                file_id = str(uuid.uuid4())[:8]
                filename = f"query_results_{file_id}.csv"
                csv_content = df.to_csv(index=False)
                await self.file_system.write_file(
                    filename, csv_content, context, overwrite=True
                )

                # 智能截断：给 LLM 的预览
                results_preview = self._format_result_for_llm(df, csv_content, row_count, columns)
                result = f"{results_preview}\n\nResults saved to file: {filename}"

                dataframe_component = DataFrameComponent.from_records(
                    records=cast(List[Dict[str, Any]], results_data),
                    title="Query Results",
                    description=f"SQL query returned {row_count} rows with {len(columns)} columns",
                )
                ui_component = UiComponent(
                    rich_component=dataframe_component,
                    simple_component=SimpleTextComponent(text=result),
                )
                metadata = {
                    "row_count": row_count,
                    "columns": columns,
                    "query_type": query_type,
                    "results": results_data,
                    "output_file": filename,
                }

            return ToolResult(
                success=True, result_for_llm=result,
                ui_component=ui_component, metadata=metadata,
            )

        except Exception as e:
            # 错误信息包含原始 SQL 和修复提示，方便 LLM 自修复
            error_message = (
                f"Error executing SQL: {str(e)}\n\n"
                f"Failed SQL: {safe_sql}\n\n"
                f"Please analyze the error and fix the SQL. "
                f"Common fixes: check column/table names, fix syntax, add proper casts."
            )
            return ToolResult(
                success=False,
                result_for_llm=error_message,
                ui_component=UiComponent(
                    rich_component=NotificationComponent(
                        type=ComponentType.NOTIFICATION,
                        level="error",
                        message=f"Error: {str(e)}",
                    ),
                    simple_component=SimpleTextComponent(text=error_message),
                ),
                error=str(e),
                metadata={"error_type": "sql_error", "failed_sql": safe_sql},
            )
