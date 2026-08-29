#!/usr/bin/env python3
"""Behavioral tests for mistake_book.py; standard library only."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import mistake_book as mb


class MistakeBookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.db_path = self.data_dir / "mistakes.sqlite3"
        self.connection = mb.connect_db(self.db_path)

    def tearDown(self) -> None:
        self.connection.close()
        self.temp_dir.cleanup()

    def payload(
        self,
        *,
        subject: str = "848理论力学",
        description: str = "动点速度合成中沿水平正方向建立投影方程并判断符号",
        source: str = "理论力学习题册 2026 版",
        number: str = "第 3 章第 8 题（2）",
        attempt_key: str = "task-1:message-1:part-2",
        occurred_at: str = "2026-01-01T08:00:00+08:00",
        force_create: bool = False,
    ) -> dict:
        return {
            "subject": subject,
            "recognizable_description": description,
            "source": source,
            "problem_number": number,
            "problem_text": (
                "已知三个速度方向，求沿水平正方向的投影关系。\n\n"
                "\\[\n"
                "\\mathbf v_a=\\mathbf v_e+\\mathbf v_r\n"
                "\\]"
            ),
            "knowledge_points": ["点的合成运动", "速度投影"],
            "user_original_thought": "先把相对速度分量移到左边，再判断方向。",
            "user_original_answer": (
                "用户写成：\n\n"
                "\\[\n"
                "v_a+v_r\\sin\\theta=v_e\\cos\\theta\n"
                "\\]"
            ),
            "error_types": ["方向/符号错误", "思路错误"],
            "error_analysis": "先凑方程外形，未依据箭头方向判断各投影的正负。",
            "correct_approach": "先选正方向，逐个投影三个速度，再按代数规则移项。",
            "key_formulas_methods": (
                "速度合成关系如下。\n\n"
                "\\[\n"
                "\\mathbf v_a=\\mathbf v_e+\\mathbf v_r\n"
                "\\]"
            ),
            "pitfall_reminder": "先判投影正负，再移项；不能先凑等式外形。",
            "context": "提问",
            "attempt_key": attempt_key,
            "occurred_at": occurred_at,
            "force_create": force_create,
        }

    def create(self, **kwargs):
        return mb.upsert_mistake(self.connection, self.db_path, self.payload(**kwargs))

    def test_new_record_has_required_state_and_export(self) -> None:
        result = self.create()
        self.assertEqual(result["action"], "created")
        record = result["record"]
        self.assertEqual(record["record_id"], "KMA-000001")
        self.assertEqual(record["subject"], "848理论力学")
        self.assertEqual(record["mastery_status"], "未掌握")
        self.assertEqual(record["stored_review_status"], "待首次复习")
        self.assertEqual(record["last_review_result"], "尚未复习")
        self.assertEqual(record["error_count"], 1)
        self.assertEqual(record["priority"], 70)
        export_path = self.data_dir / "错题集.md"
        self.assertTrue(export_path.exists())
        exported = export_path.read_text(encoding="utf-8")
        self.assertIn("KMA-000001", exported)
        self.assertEqual(mb.lint_markdown(exported, "export"), [])

    def test_export_uses_mobile_first_single_column_layout(self) -> None:
        self.create()
        exported = (self.data_dir / "错题集.md").read_text(encoding="utf-8")
        self.assertIn("### KMA-000001\n\n#### 题目摘要", exported)
        self.assertNotIn("### KMA-000001 ·", exported)
        self.assertNotIn("|---", exported)
        self.assertIn("\n---\n\n### KMA-000001", exported)

    def test_same_attempt_is_idempotent(self) -> None:
        first = self.create()
        second_payload = self.payload()
        second_payload["error_analysis"] = "补充后的同一次错误分析。"
        second = mb.upsert_mistake(self.connection, self.db_path, second_payload)
        self.assertEqual(first["record"]["record_id"], second["record"]["record_id"])
        self.assertEqual(second["action"], "same_attempt_updated")
        self.assertEqual(second["record"]["error_count"], 1)
        self.assertEqual(second["record"]["exposure_count"], 1)
        attempts = mb.record_to_dict(
            self.connection,
            mb.get_record_row(self.connection, "KMA-000001"),
            include_attempts=True,
        )["attempts"]
        self.assertEqual(len(attempts), 1)

    def test_same_attempt_retry_preserves_omitted_fields_and_time(self) -> None:
        first = self.create()
        original_due = first["record"]["next_review_at"]
        retry = self.payload()
        retry.pop("user_original_thought")
        retry.pop("user_original_answer")
        retry.pop("occurred_at")
        retry.pop("context")
        result = mb.upsert_mistake(self.connection, self.db_path, retry)
        self.assertEqual(result["record"]["latest_user_thought"], "先把相对速度分量移到左边，再判断方向。")
        self.assertIn("v_a+v_r", result["record"]["latest_user_answer"])
        self.assertEqual(result["record"]["last_exposed_at"], "2026-01-01T08:00:00+08:00")
        self.assertEqual(result["record"]["next_review_at"], original_due)

    def test_second_error_updates_one_record_and_raises_priority(self) -> None:
        first = self.create()
        second = self.create(
            attempt_key="task-1:message-9:part-2",
            occurred_at="2026-01-10T08:00:00+08:00",
        )
        self.assertEqual(first["record"]["record_id"], second["record"]["record_id"])
        self.assertEqual(second["record"]["error_count"], 2)
        self.assertEqual(second["record"]["repeat_label"], "二刷仍错")
        self.assertGreater(second["record"]["priority"], first["record"]["priority"])
        count = self.connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0]
        self.assertEqual(count, 1)

    def test_same_topic_different_question_is_not_merged_when_confirmed(self) -> None:
        self.create()
        second = self.create(
            description="动点速度合成中沿水平正方向建立投影方程并判断符号的另一变式",
            number="第 3 章第 9 题（1）",
            attempt_key="task-2:message-1:part-1",
            force_create=True,
        )
        self.assertEqual(second["action"], "created")
        self.assertEqual(second["record"]["record_id"], "KMA-000002")

    def test_similar_unidentified_problem_requires_duplicate_decision(self) -> None:
        self.create()
        payload = self.payload(
            description="速度合成题中沿水平方向写投影关系并分析各项正负号",
            source=mb.MISSING,
            number=mb.MISSING,
            attempt_key="task-3:message-1:part-1",
        )
        payload["problem_text"] = (
            "已知三个速度方向，求沿水平正向的投影关系。\n\n"
            "\\[\n"
            "\\mathbf v_a=\\mathbf v_e+\\mathbf v_r\n"
            "\\]"
        )
        with self.assertRaises(mb.PossibleDuplicateError):
            mb.upsert_mistake(self.connection, self.db_path, payload)
        count = self.connection.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0]
        self.assertEqual(count, 1)

    def test_review_mastery_then_relapse(self) -> None:
        created = self.create()
        record_id = created["record"]["record_id"]
        first_correct = mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "正确",
                "user_thought": "先定正方向，再逐项投影。",
                "user_answer": "本次独立完成。",
                "notes": "无提示完成。",
                "attempt_key": "review-1",
                "reviewed_at": "2026-01-02T08:00:00+08:00",
            },
        )
        self.assertEqual(first_correct["record"]["mastery_status"], "掌握中")
        second_correct = mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "正确",
                "user_thought": "再次独立按方向投影。",
                "user_answer": "再次正确。",
                "notes": "能说明符号来源。",
                "attempt_key": "review-2",
                "reviewed_at": "2026-01-05T08:00:00+08:00",
            },
        )
        self.assertEqual(second_correct["record"]["mastery_status"], "已掌握但需间隔复习")
        relapse = mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "错误",
                "user_thought": "又先移项。",
                "user_answer": "符号再次写反。",
                "notes": "复发。",
                "attempt_key": "review-3",
                "reviewed_at": "2026-01-20T08:00:00+08:00",
            },
        )
        self.assertEqual(relapse["record"]["mastery_status"], "未掌握")
        self.assertEqual(relapse["record"]["error_count"], 2)
        self.assertEqual(relapse["record"]["repeat_label"], "二刷仍错")
        self.assertEqual(relapse["record"]["review_stage"], 0)

    def test_backdated_error_replays_in_chronological_order(self) -> None:
        record_id = self.create()["record"]["record_id"]
        mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "正确",
                "user_thought": "一月十日独立正确。",
                "user_answer": "正确。",
                "notes": "无提示。",
                "attempt_key": "review-jan10",
                "reviewed_at": "2026-01-10T08:00:00+08:00",
            },
        )
        backdated = self.payload(
            attempt_key="backdated-jan5",
            occurred_at="2026-01-05T08:00:00+08:00",
        )
        backdated["record_id"] = record_id
        result = mb.upsert_mistake(self.connection, self.db_path, backdated)
        self.assertEqual(result["record"]["mastery_status"], "掌握中")
        self.assertEqual(result["record"]["last_review_at"], "2026-01-10T08:00:00+08:00")
        self.assertEqual(result["record"]["last_exposed_at"], "2026-01-10T08:00:00+08:00")
        self.assertEqual(result["record"]["next_review_at"], "2026-01-11T08:00:00+08:00")

    def test_same_review_retry_preserves_omitted_fields_and_time(self) -> None:
        record_id = self.create()["record"]["record_id"]
        mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "正确",
                "user_thought": "原复习思路。",
                "user_answer": "原复习答案。",
                "notes": "原复习备注。",
                "attempt_key": "review-idempotent",
                "reviewed_at": "2026-01-10T08:00:00+08:00",
            },
        )
        result = mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "正确",
                "attempt_key": "review-idempotent",
            },
        )
        self.assertEqual(result["record"]["last_review_at"], "2026-01-10T08:00:00+08:00")
        self.assertEqual(result["record"]["latest_user_thought"], "原复习思路。")
        attempt = mb.record_to_dict(
            self.connection,
            mb.get_record_row(self.connection, record_id),
            include_attempts=True,
        )["attempts"][-1]
        self.assertEqual(attempt["notes"], "原复习备注。")

    def test_correct_and_explained_marks_interval_review(self) -> None:
        record_id = self.create()["record"]["record_id"]
        result = mb.record_review(
            self.connection,
            self.db_path,
            {
                "record_id": record_id,
                "result": "correct_explained",
                "attempt_key": "review-explained",
                "user_thought": "能独立解释三个投影符号。",
                "user_answer": "正确。",
                "notes": "强掌握证据。",
                "reviewed_at": "2026-02-01T08:00:00+08:00",
            },
        )
        self.assertEqual(result["record"]["mastery_status"], "已掌握但需间隔复习")
        self.assertEqual(result["record"]["last_review_result"], "正确且能解释")

    def test_queue_is_due_first_priority_order_and_does_not_leak_solution(self) -> None:
        self.create()
        self.create(
            attempt_key="repeat-2",
            occurred_at="2026-01-03T08:00:00+08:00",
        )
        self.create(
            description="平面力系中计算合力矩并判断正负号",
            number="第 4 章第 2 题",
            attempt_key="other-1",
            force_create=True,
        )
        queue = mb.build_review_queue(
            self.connection,
            "848理论力学",
            5,
            False,
            "2026-08-28T12:00:00+08:00",
        )
        self.assertEqual(queue["items"][0]["record_id"], "KMA-000001")
        self.assertNotIn("correct_approach", queue["items"][0])
        self.assertFalse(queue["early_review"])

    def test_allow_early_only_when_nothing_due(self) -> None:
        created = self.create(occurred_at="2099-01-01T08:00:00+08:00")
        queue = mb.build_review_queue(
            self.connection,
            None,
            5,
            True,
            "2099-01-01T09:00:00+08:00",
        )
        self.assertTrue(queue["early_review"])
        self.assertEqual(queue["items"][0]["record_id"], created["record"]["record_id"])

    def test_latex_lint_rejects_inline_and_chinese_math(self) -> None:
        inline = self.payload()
        inline["correct_approach"] = "先算 $v_a$，再判断。"
        with self.assertRaises(mb.ValidationError):
            mb.normalize_upsert_payload(inline)
        chinese_math = self.payload()
        chinese_math["key_formulas_methods"] = "\\[\n\\text{速度}=v\n\\]"
        with self.assertRaises(mb.ValidationError):
            mb.normalize_upsert_payload(chinese_math)

    def test_latex_lint_allows_english_currency(self) -> None:
        payload = self.payload(subject="英语二")
        payload["problem_text"] = "The price rose from $5 to $10 during the period."
        normalized = mb.normalize_upsert_payload(payload)
        self.assertEqual(normalized["problem_text"], payload["problem_text"])

    def test_latex_lint_rejects_unbalanced_unsupported_and_list_math(self) -> None:
        self.assertTrue(mb.lint_markdown("\\[\n\\text{中文}", "bad"))
        self.assertTrue(mb.lint_markdown("unclosed $x", "bad"))
        self.assertTrue(
            mb.lint_markdown("\\begin{align}\n\\text{中文}=x\n\\end{align}", "bad")
        )
        payload = self.payload()
        payload["knowledge_points"] = ["$x$", "速度投影"]
        with self.assertRaises(mb.ValidationError):
            mb.normalize_upsert_payload(payload)
        valid = "\\[\n\\begin{aligned}\nx&=1\\\\\ny&=2\n\\end{aligned}\n\\]"
        self.assertEqual(mb.lint_markdown(valid, "valid"), [])

    def test_missing_original_fields_are_not_invented(self) -> None:
        payload = self.payload()
        payload.pop("user_original_thought")
        payload.pop("user_original_answer")
        result = mb.upsert_mistake(self.connection, self.db_path, payload)
        self.assertEqual(result["record"]["first_user_thought"], mb.MISSING)
        self.assertEqual(result["record"]["first_user_answer"], mb.MISSING)

    def test_undo_recalculates_counts_and_keeps_audit(self) -> None:
        self.create()
        self.create(attempt_key="second-error", occurred_at="2026-01-10T08:00:00+08:00")
        result = mb.undo_attempt(
            self.connection,
            self.db_path,
            "KMA-000001",
            "second-error",
            "测试撤销",
        )
        self.assertEqual(result["record"]["error_count"], 1)
        self.assertEqual(result["record"]["repeat_label"], "")
        attempts = result["record"]["attempts"]
        voided = [item for item in attempts if item["attempt_key"] == "second-error"][0]
        self.assertIsNotNone(voided["voided_at"])

    def test_undo_restores_previous_diagnosis_and_error_types(self) -> None:
        first_payload = self.payload()
        first_payload["error_analysis"] = "分析 A"
        first_payload["correct_approach"] = "方法 A"
        first_payload["error_types"] = ["错误类型 A"]
        mb.upsert_mistake(self.connection, self.db_path, first_payload)
        second_payload = self.payload(
            attempt_key="diagnosis-b",
            occurred_at="2026-01-10T08:00:00+08:00",
        )
        second_payload["error_analysis"] = "分析 B"
        second_payload["correct_approach"] = "方法 B"
        second_payload["error_types"] = ["错误类型 B"]
        mb.upsert_mistake(self.connection, self.db_path, second_payload)
        result = mb.undo_attempt(
            self.connection, self.db_path, "KMA-000001", "diagnosis-b", "撤销 B"
        )
        self.assertEqual(result["record"]["error_analysis"], "分析 A")
        self.assertEqual(result["record"]["correct_approach"], "方法 A")
        self.assertEqual(result["record"]["error_types"], ["错误类型 A"])

    def test_undo_preserves_explicit_archive_and_empty_restore_is_rejected(self) -> None:
        self.create()
        self.create(attempt_key="archive-second", occurred_at="2026-01-10T08:00:00+08:00")
        mb.set_archived(self.connection, self.db_path, "KMA-000001", True)
        still_archived = mb.undo_attempt(
            self.connection, self.db_path, "KMA-000001", "archive-second", "撤销第二次"
        )
        self.assertTrue(still_archived["record"]["archived"])
        empty = mb.undo_attempt(
            self.connection,
            self.db_path,
            "KMA-000001",
            "task-1:message-1:part-2",
            "撤销最后一次",
        )
        self.assertEqual(empty["record"]["exposure_count"], 0)
        self.assertEqual(empty["record"]["last_review_result"], "尚未复习")
        self.assertIsNone(empty["record"]["next_review_at"])
        with self.assertRaises(mb.ValidationError):
            mb.set_archived(self.connection, self.db_path, "KMA-000001", False)

    def test_voided_attempt_key_cannot_be_reused(self) -> None:
        self.create()
        mb.undo_attempt(
            self.connection,
            self.db_path,
            "KMA-000001",
            "task-1:message-1:part-2",
            "测试撤销",
        )
        with self.assertRaises(mb.ValidationError):
            self.create()

    def test_edit_does_not_increment_error_count(self) -> None:
        self.create()
        result = mb.edit_record(
            self.connection,
            self.db_path,
            {
                "record_id": "KMA-000001",
                "problem_number": "第 3 章第 8 题（3）",
                "pitfall_reminder": "先画方向图，再逐项投影。",
            },
        )
        self.assertEqual(result["record"]["problem_number"], "第 3 章第 8 题（3）")
        self.assertEqual(result["record"]["error_count"], 1)

    def test_all_four_subjects_can_be_persisted(self) -> None:
        for index, subject in enumerate(mb.SUBJECTS, start=1):
            payload = self.payload(
                subject=subject,
                description=f"{subject} 可识别错题描述编号 {index}，用于覆盖性测试",
                source=f"{subject} 练习册",
                number=f"第 {index} 题",
                attempt_key=f"subject-{index}",
                force_create=True,
            )
            mb.upsert_mistake(self.connection, self.db_path, payload)
        stats = mb.stats(self.connection)
        self.assertEqual(stats["total_active"], 4)
        self.assertTrue(all(stats["by_subject"][subject] == 1 for subject in mb.SUBJECTS))

    def test_archive_restore_and_persistence_across_connection(self) -> None:
        self.create()
        archived = mb.set_archived(self.connection, self.db_path, "KMA-000001", True)
        self.assertTrue(archived["record"]["archived"])
        restored = mb.set_archived(self.connection, self.db_path, "KMA-000001", False)
        self.assertFalse(restored["record"]["archived"])
        self.connection.close()
        self.connection = mb.connect_db(self.db_path)
        row = mb.get_record_row(self.connection, "KMA-000001")
        self.assertEqual(row["error_count"], 1)

    def test_conflicting_exact_aliases_abort_without_overwrite(self) -> None:
        first = self.payload(
            description="第一道具有独立来源和题号的理论力学错题记录",
            source="来源 A",
            number="题号 A",
        )
        first["dedupe_key"] = "DEDUP-A"
        mb.upsert_mistake(self.connection, self.db_path, first)
        second = self.payload(
            description="第二道内容完全不同且具有独立来源题号的政治错题记录",
            source="来源 B",
            number="题号 B",
            attempt_key="record-b",
            force_create=True,
        )
        second["problem_text"] = "政治材料题的完整可识别题面，与速度合成无关。"
        second["dedupe_key"] = "DEDUP-B"
        mb.upsert_mistake(self.connection, self.db_path, second)
        conflict = self.payload(
            description="冲突载荷",
            source="来源 B",
            number="题号 B",
            attempt_key="conflict",
        )
        conflict["problem_text"] = "政治材料题的完整可识别题面，与速度合成无关。"
        conflict["dedupe_key"] = "DEDUP-A"
        with self.assertRaises(mb.ValidationError):
            mb.upsert_mistake(self.connection, self.db_path, conflict)
        first_row = mb.get_record_row(self.connection, "KMA-000001")
        second_row = mb.get_record_row(self.connection, "KMA-000002")
        self.assertEqual(first_row["source"], "来源 A")
        self.assertEqual(second_row["source"], "来源 B")

    def test_export_rejects_database_and_sidecar_collisions(self) -> None:
        self.create()
        with self.assertRaises(mb.ValidationError):
            mb.export_markdown(self.connection, self.db_path)
        with self.assertRaises(mb.ValidationError):
            mb.export_markdown(self.connection, Path(str(self.db_path) + "-wal"))
        self.assertEqual(self.connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_doctor_reports_integrity(self) -> None:
        result = mb.doctor(self.connection, self.db_path)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["integrity_check"], "ok")
        self.assertTrue(result["latex_lint_self_test"])

    def test_stats_due_count_compares_instants_not_iso_strings(self) -> None:
        self.create()
        with self.connection:
            self.connection.execute(
                "UPDATE mistakes SET next_review_at=? WHERE id=1",
                ("2026-01-01T10:00:00+08:00",),
            )
        fixed_now = datetime.fromisoformat("2026-01-01T03:00:00+00:00")
        with patch.object(mb, "local_now", return_value=fixed_now):
            result = mb.stats(self.connection)
        self.assertEqual(result["due_now"], 1)

    def test_export_directory_can_be_separated_for_android_sync(self) -> None:
        sync_dir = self.data_dir / "android-sync"
        with patch.dict("os.environ", {"KAOYAN_MISTAKE_EXPORT_DIR": str(sync_dir)}):
            result = self.create()
        expected = sync_dir / "错题集.md"
        self.assertEqual(Path(result["markdown_export"]), expected.resolve())
        self.assertTrue(expected.exists())

    def test_cli_returns_json_validation_error(self) -> None:
        payload = self.payload()
        payload["correct_approach"] = "把 $x$ 放在中文句子里。"
        payload_path = self.data_dir / "invalid.json"
        payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        process = subprocess.run(
            [
                sys.executable,
                str(Path(mb.__file__)),
                "--db",
                str(self.db_path),
                "upsert",
                "--input",
                str(payload_path),
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(process.returncode, 2)
        response = json.loads(process.stdout)
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["error_type"], "validation")


if __name__ == "__main__":
    unittest.main(verbosity=2)
