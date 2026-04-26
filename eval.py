"""
评估脚本 — 跑 eval_data.json 中的测试用例，对比生成 SQL 与标准答案。

用法：uv run main.py eval
"""

import asyncio
import json
import sys
import time
from pathlib import Path

from agent.core import create_agent, make_request_context
from config.settings import get_settings


EVAL_DATA = Path(__file__).parent / "eval_data.json"


async def run_eval():
    print("=" * 60)
    print("Vanna Agent Evaluation")
    print("=" * 60)

    # 加载测试数据
    test_cases = json.loads(EVAL_DATA.read_text(encoding="utf-8"))
    print(f"\nLoaded {len(test_cases)} test cases\n")

    # 创建 agent
    print("Creating agent...")
    agent = create_agent()

    results = []
    total = len(test_cases)
    passed = 0
    failed = 0
    errors = 0

    for i, tc in enumerate(test_cases, 1):
        question = tc["question"]
        expected_sql = tc["expected_sql"]
        tc_id = tc["id"]

        print(f"\n--- [{i}/{total}] {tc_id}: {question} ---")

        try:
            start = time.time()
            ctx = make_request_context()
            response = await agent.send_message(ctx, question)
            elapsed = time.time() - start

            # 从响应中提取生成的 SQL
            generated_sql = _extract_sql_from_response(response)

            if generated_sql:
                # 检查 SQL 是否可执行（通过检查关键词匹配度）
                similarity = _sql_similarity(generated_sql, expected_sql)
                uses_right_tables = _check_tables(generated_sql, expected_sql)

                result = {
                    "id": tc_id,
                    "question": question,
                    "status": "PASS" if similarity > 0.3 and uses_right_tables else "PARTIAL",
                    "generated_sql": generated_sql,
                    "expected_sql": expected_sql,
                    "similarity": similarity,
                    "uses_right_tables": uses_right_tables,
                    "elapsed": round(elapsed, 2),
                }

                if similarity > 0.3 and uses_right_tables:
                    passed += 1
                    print(f"  PASS (similarity: {similarity:.2f}, {elapsed:.1f}s)")
                else:
                    failed += 1
                    print(f"  PARTIAL (similarity: {similarity:.2f}, tables: {uses_right_tables})")
            else:
                result = {
                    "id": tc_id,
                    "question": question,
                    "status": "NO_SQL",
                    "generated_sql": None,
                    "expected_sql": expected_sql,
                    "elapsed": round(elapsed, 2),
                }
                failed += 1
                print(f"  NO_SQL_GENERATED ({elapsed:.1f}s)")

            # 打印 SQL 对比
            print(f"  Expected: {expected_sql[:100]}...")
            if generated_sql:
                print(f"  Got:      {generated_sql[:100]}...")

        except Exception as e:
            errors += 1
            result = {
                "id": tc_id,
                "question": question,
                "status": "ERROR",
                "error": str(e),
                "expected_sql": expected_sql,
            }
            print(f"  ERROR: {e}")

        results.append(result)

    # 汇总
    print("\n" + "=" * 60)
    print(f"Results: {passed}/{total} passed, {failed} partial/no-sql, {errors} errors")
    print(f"Accuracy: {passed/total*100:.0f}%")
    print("=" * 60)

    # 保存详细结果
    output_file = Path("data/eval_results.json")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"Detailed results saved to {output_file}")


def _extract_sql_from_response(response) -> str | None:
    """从 Agent 响应中提取生成的 SQL。"""
    if response is None:
        return None

    # 检查 metadata 中的 tool calls
    if hasattr(response, "metadata") and response.metadata:
        tool_calls = response.metadata.get("tool_calls", [])
        for tc in tool_calls:
            if tc.get("tool_name") == "run_sql":
                args = tc.get("args", {})
                sql = args.get("sql", "")
                if sql:
                    return sql

    # 检查 components
    if hasattr(response, "ui_components"):
        for comp in response.ui_components:
            if hasattr(comp, "metadata") and comp.metadata:
                sql = comp.metadata.get("sql", "")
                if sql:
                    return sql

    # 尝试从 result 文本中提取
    if hasattr(response, "result_text") and response.result_text:
        return None  # 无法直接从文本提取

    return None


def _sql_similarity(generated: str, expected: str) -> float:
    """简单的 SQL 相似度：基于关键词重叠。"""
    def normalize(s):
        return set(s.upper().replace(";", "").replace("\n", " ").split())

    gen_words = normalize(generated)
    exp_words = normalize(expected)

    if not exp_words:
        return 0.0

    overlap = len(gen_words & exp_words)
    return overlap / max(len(exp_words), 1)


def _check_tables(generated: str, expected: str) -> bool:
    """检查生成的 SQL 是否使用了正确的表。"""
    import re

    def extract_tables(sql):
        # 提取 FROM/JOIN 后的表名
        pattern = r'(?:FROM|JOIN)\s+(\w+)'
        return set(t.upper() for t in re.findall(pattern, sql, re.IGNORECASE))

    gen_tables = extract_tables(generated)
    exp_tables = extract_tables(expected)

    if not exp_tables:
        return True

    # 至少匹配一半的表
    overlap = len(gen_tables & exp_tables)
    return overlap >= len(exp_tables) / 2


if __name__ == "__main__":
    asyncio.run(run_eval())
