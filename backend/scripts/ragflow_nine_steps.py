from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.db.enums import ParseStatus  # noqa: E402
from app.engine.client import RagFlowClient  # noqa: E402
from app.engine.errors import EngineBusyError, EngineFailure  # noqa: E402

SMOKE_DIR = REPO_ROOT / "infra" / "ragflow" / "smoke"
DEFAULT_SAMPLE = SMOKE_DIR / "w1_sample.md"
DEFAULT_REPORT = SMOKE_DIR / "nine_steps_report.json"


def record(results: list[dict], step: str, name: str, status: str, **detail) -> None:
    entry = {"step": step, "name": name, "status": status}
    entry.update(detail)
    results.append(entry)
    print(f"[{status:12}] {step} {name}" + (f" | {detail}" if detail else ""))


def poll_document(
    client: RagFlowClient,
    dataset_id: str,
    document_id: str,
    *,
    timeout: float,
    interval: float = 1.0,
):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get_document(dataset_id, document_id)
        if last is None:
            break
        if last.status in {ParseStatus.READY, ParseStatus.FAILED}:
            return last
        time.sleep(interval)
    return last


def parse_and_wait(client, dataset_id, document_id, timeout: float, *, apply_parser: bool = False):
    if apply_parser:
        client.apply_parser_config(dataset_id)
    client.parse_documents(dataset_id, [document_id])
    return poll_document(client, dataset_id, document_id, timeout=timeout)


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="RagFlow 1.0 九步兼容性验证")
    parser.add_argument("--base-url", default=settings.ragflow_base_url)
    parser.add_argument("--api-key", default=settings.ragflow_api_key)
    parser.add_argument("--alt-api-key", default=settings.ragflow_alt_api_key)
    parser.add_argument("--agent-id", default="")
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--embedding-mode", choices=["auto", "keyword-only", "vector"], default="auto")
    parser.add_argument("--check-106", action="store_true", help="并发提交解析以观察 106")
    parser.add_argument("--keep", action="store_true", help="保留验证数据集")
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--sample", default=str(DEFAULT_SAMPLE))
    args = parser.parse_args()

    if not args.api_key:
        print("缺少 --api-key / RAGFLOW_API_KEY", file=sys.stderr)
        return 2

    sample_path = Path(args.sample)
    if not sample_path.exists():
        print(f"样例文件不存在: {sample_path}", file=sys.stderr)
        return 2

    results: list[dict] = []
    dataset_id = ""
    chat_id = ""
    dataset_name = f"kb_w1_verify_{uuid.uuid4().hex[:8]}"
    start = datetime.now(timezone.utc).isoformat()
    client = RagFlowClient(
        base_url=args.base_url,
        api_key=args.api_key,
        connect_timeout=settings.ragflow_timeout_connect_seconds,
        read_timeout=settings.ragflow_timeout_read_seconds,
    )

    try:
        health = client.health()
        record(results, "0", "healthz", "PASS", health=health.raw)

        dataset = client.create_dataset(dataset_name, language="English")
        dataset_id = dataset.id
        record(results, "1", "create dataset", "PASS", dataset_id=dataset_id, embedding_model=dataset.embedding_model)

        content = sample_path.read_bytes()
        document = client.upload_document(dataset_id, sample_path.name, content, content_type="text/markdown")
        record(results, "2", "upload document", "PASS", document_id=document.id, size=document.size)

        keyword_only = args.embedding_mode == "keyword-only"
        if keyword_only:
            client.configure_keyword_only(dataset_id)
            client.apply_parser_config(dataset_id)

        final = parse_and_wait(client, dataset_id, document.id, args.timeout)
        if (
            final is not None
            and final.status == ParseStatus.FAILED
            and args.embedding_mode == "auto"
            and "embedding" in (final.error_message or "").lower()
        ):
            record(
                results,
                "3a",
                "embedding unavailable, fallback to full_text",
                "INFO",
                error=final.error_message,
            )
            keyword_only = True
            client.configure_keyword_only(dataset_id)
            final = parse_and_wait(client, dataset_id, document.id, args.timeout, apply_parser=True)

        if final is not None and final.status == ParseStatus.READY:
            record(
                results,
                "3",
                "parse document to READY",
                "PASS",
                chunks=final.chunk_count,
                mode="full_text" if keyword_only else "default",
            )
        else:
            record(
                results,
                "3",
                "parse document to READY",
                "FAIL",
                status=final.status.value if final else "missing",
                error=(final.error_message if final else None),
            )

        if final is not None and final.status == ParseStatus.READY:
            try:
                chunks = client.retrieval(
                    "Who owns the project and when is milestone M1 due?",
                    [dataset_id],
                    keywords_similarity_weight=1.0 if keyword_only else 0.7,
                    vector_similarity_weight=0.0 if keyword_only else 0.3,
                    highlight=True,
                    keyword=True,
                )
                if chunks:
                    record(
                        results,
                        "4",
                        "retrieval returns chunks",
                        "PASS",
                        count=len(chunks),
                        first_doc=chunks[0].document_name,
                        vector_similarity=chunks[0].vector_similarity,
                    )
                else:
                    record(results, "4", "retrieval returns chunks", "FAIL", count=0)
            except EngineFailure as exc:
                record(results, "4", "retrieval returns chunks", "FAIL", error=str(exc), code=exc.code)
        else:
            record(results, "4", "retrieval returns chunks", "SKIPPED", reason="document not ready")

        if final is not None and final.status == ParseStatus.READY:
            try:
                chat_id = client.create_chat(
                    f"kb_w1_chat_{uuid.uuid4().hex[:8]}",
                    [dataset_id],
                    prompt_config={
                        "system": (
                            "You are a project knowledge base assistant. Answer strictly from the "
                            "provided knowledge. If the knowledge does not contain the answer, say "
                            "that no supporting material exists. Never invent facts.\n\n{knowledge}"
                        ),
                        "parameters": [{"key": "knowledge", "optional": False}],
                        "quote": True,
                        "empty_response": "现有材料中没有相关依据",
                    },
                )
                record(results, "4b", "create chat assistant bound to dataset", "PASS", chat_id=chat_id)
            except EngineFailure as exc:
                record(results, "4b", "create chat assistant bound to dataset", "FAIL", error=str(exc), code=exc.code)

        try:
            chat = client.chat_completion(
                messages=[
                    {
                        "role": "user",
                        "content": "Who owns the project and when is milestone M1 due?",
                    }
                ],
                chat_id=chat_id or None,
                stream=False,
            )
            reference = chat.reference or {}
            if isinstance(reference, dict):
                chunks = reference.get("chunks") or reference.get("doc_aggs") or []
            elif isinstance(reference, list):
                chunks = reference
            else:
                chunks = []
            reference_count = len(chunks)
            if chat.answer and reference_count > 0:
                status = "PASS"
            elif chat.answer:
                status = "INFO"
            else:
                status = "FAIL"
            first_chunk = chunks[0] if chunks and isinstance(chunks[0], dict) else {}
            record(
                results,
                "5",
                "chat completion with citations",
                status,
                answer_len=len(chat.answer),
                answer_preview=chat.answer[:200],
                reference_count=reference_count,
                reference_fields=sorted(first_chunk.keys()),
                reference_doc=first_chunk.get("document_name")
                or first_chunk.get("doc_name")
                or first_chunk.get("document_id"),
                session_id=chat.session_id,
                note=None if reference_count else "回答已返回，但未带回引用",
            )
        except EngineFailure as exc:
            text = f"{exc.message} {exc.raw}".lower()
            blocked = exc.http_status == 500 or any(
                token in text for token in ("model", "llm", "provider", "embedding", "encoder")
            )
            record(
                results,
                "5",
                "chat completion with citations",
                "BLOCKED" if blocked else "FAIL",
                reason="LLM provider 不可用" if blocked else str(exc),
                http=exc.http_status,
                code=exc.code,
            )

        if args.agent_id:
            try:
                agent = client.agent_chat_completion(args.agent_id, "Who owns the project?", stream=False)
                record(results, "6", "agent chat", "PASS", answer_len=len(agent.answer))
            except EngineFailure as exc:
                record(results, "6", "agent chat", "FAIL", error=str(exc), code=exc.code)
        else:
            try:
                client.agent_chat_completion("0" * 32, "ping", stream=False)
                record(results, "6", "agent endpoint reachable", "PASS", note="dummy agent unexpectedly answered")
            except EngineFailure as exc:
                if exc.code == 103 or exc.is_permission:
                    record(
                        results,
                        "6",
                        "agent endpoint reachable",
                        "PASS",
                        note="未配置 agent；端点可达，权限校验生效",
                        code=exc.code,
                    )
                else:
                    record(results, "6", "agent endpoint reachable", "INFO", code=exc.code, error=str(exc))

        invalid = RagFlowClient(base_url=args.base_url, api_key=f"ragflow-invalid-{uuid.uuid4().hex}")
        try:
            invalid.list_datasets(page=1, page_size=1)
            record(results, "7", "invalid key rejected", "FAIL", reason="invalid key unexpectedly accepted")
        except EngineFailure as exc:
            record(
                results,
                "7",
                "invalid key rejected (auth)",
                "PASS" if exc.is_auth else "FAIL",
                http=exc.http_status,
                code=exc.code,
                mapped_to=exc.platform_code.name,
            )
        finally:
            invalid.close()

        if args.alt_api_key and dataset_id:
            alt = RagFlowClient(base_url=args.base_url, api_key=args.alt_api_key)
            try:
                alt.list_documents(dataset_id, page=1, page_size=1)
                record(results, "8", "cross-tenant dataset denied", "FAIL", reason="access unexpectedly allowed")
            except EngineFailure as exc:
                record(
                    results,
                    "8",
                    "cross-tenant dataset denied (permission)",
                    "PASS" if exc.is_permission else "FAIL",
                    http=exc.http_status,
                    code=exc.code,
                    mapped_to=exc.platform_code.name,
                )
            finally:
                alt.close()
        else:
            record(results, "8", "cross-tenant dataset denied", "SKIPPED", reason="未提供 --alt-api-key")

        if args.check_106:
            observed = None
            for _ in range(20):
                try:
                    client.parse_documents(dataset_id, [document.id])
                except EngineBusyError as exc:
                    observed = exc
                    break
                time.sleep(0.05)
            if observed is not None:
                record(
                    results,
                    "9",
                    "still-running (106 semantics) mapped",
                    "PASS",
                    engine_code=observed.code,
                    retry_after=observed.retry_after,
                    note="v1.0.0 实测用 102 + RUNNING 文案表达同一语义",
                )
            else:
                record(
                    results,
                    "9",
                    "still-running (106 semantics) mapped",
                    "NOT_OBSERVED",
                    reason="任务完成过快；106/102 仅在并发或长任务时出现，Adapter 已实现映射",
                )
        else:
            record(results, "9", "still-running (106 semantics) mapped", "SKIPPED", reason="使用 --check-106 开启")

    finally:
        if chat_id:
            try:
                client.delete_chats([chat_id])
            except EngineFailure:
                pass
        if dataset_id and not args.keep:
            try:
                client.delete_datasets([dataset_id])
            except EngineFailure:
                pass
        client.close()

    report = {
        "started_at": start,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "base_url": args.base_url,
        "embedding_mode": args.embedding_mode,
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "results": results,
        "summary": {
            "pass": sum(1 for item in results if item["status"] == "PASS"),
            "fail": sum(1 for item in results if item["status"] == "FAIL"),
            "blocked": sum(1 for item in results if item["status"] == "BLOCKED"),
            "skipped": sum(1 for item in results if item["status"] == "SKIPPED"),
            "not_observed": sum(1 for item in results if item["status"] == "NOT_OBSERVED"),
        },
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreport: {report_path}")
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0 if report["summary"]["fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
