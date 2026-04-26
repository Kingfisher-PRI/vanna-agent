"""
自定义 RunSqlTool — 提高结果截断上限，避免 LLM 重复查询。

Vanna 默认只给 LLM 看 1000 字符的查询结果，导致 LLM 以为数据不完整而重查。
这里把上限提高到 5000 字符。
"""

from typing import Any, Dict, List, Optional, Type, cast
import uuid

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

# 结果截断上限（字符数）
RESULT_PREVIEW_LIMIT = 5000


class SmartRunSqlTool(Tool[RunSqlToolArgs]):
    """SQL 执行工具，提高结果预览上限。"""

    def __init__(self, sql_runner: SqlRunner, file_system: Optional[FileSystem] = None):
        self.sql_runner = sql_runner
        self.file_system = file_system or LocalFileSystem()

    @property
    def name(self) -> str:
        return "run_sql"

    @property
    def description(self) -> str:
        return "Execute SQL queries against the configured database"

    def get_args_schema(self) -> Type[RunSqlToolArgs]:
        return RunSqlToolArgs

    async def execute(self, context: ToolContext, args: RunSqlToolArgs) -> ToolResult:
        try:
            df = await self.sql_runner.run_sql(args, context)
            query_type = args.sql.strip().upper().split()[0]

            if query_type == "SELECT":
                if df.empty:
                    result = "Query executed successfully. No rows returned."
                    ui_component = UiComponent(
                        rich_component=DataFrameComponent(rows=[], columns=[], title="Query Results", description="No rows returned"),
                        simple_component=SimpleTextComponent(text=result),
                    )
                    metadata = {"row_count": 0, "columns": [], "query_type": query_type, "results": []}
                else:
                    results_data = df.to_dict("records")
                    columns = df.columns.tolist()
                    row_count = len(df)

                    # Save full CSV for downstream
                    file_id = str(uuid.uuid4())[:8]
                    filename = f"query_results_{file_id}.csv"
                    csv_content = df.to_csv(index=False)
                    await self.file_system.write_file(filename, csv_content, context, overwrite=True)

                    # 给 LLM 的预览（提高上限）
                    results_preview = csv_content
                    if len(results_preview) > RESULT_PREVIEW_LIMIT:
                        results_preview = (
                            results_preview[:RESULT_PREVIEW_LIMIT]
                            + f"\n\n(Results truncated. Total: {row_count} rows, {len(columns)} columns. "
                            + "Full results are shown to the user. Just summarize what you see.)"
                        )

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
            else:
                rows_affected = len(df) if not df.empty else 0
                result = f"Query executed successfully. {rows_affected} row(s) affected."
                metadata = {"rows_affected": rows_affected, "query_type": query_type}
                ui_component = UiComponent(
                    rich_component=NotificationComponent(
                        type=ComponentType.NOTIFICATION, level="success", message=result
                    ),
                    simple_component=SimpleTextComponent(text=result),
                )

            return ToolResult(success=True, result_for_llm=result, ui_component=ui_component, metadata=metadata)

        except Exception as e:
            error_message = f"Error executing query: {str(e)}"
            return ToolResult(
                success=False,
                result_for_llm=error_message,
                ui_component=UiComponent(
                    rich_component=NotificationComponent(type=ComponentType.NOTIFICATION, level="error", message=error_message),
                    simple_component=SimpleTextComponent(text=error_message),
                ),
                error=str(e),
                metadata={"error_type": "sql_error"},
            )
