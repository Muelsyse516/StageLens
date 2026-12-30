"""不同专业的文字 PDF → 本地题单 → 逐题复盘。"""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pymupdf
import pytest

from member4.backend.member4_week1 import app
from member4.backend.routes import review
from member4.backend.routes.settings import AISettings
from member4.core.scoring import advisor


@pytest.fixture
def client():
    with TestClient(app) as browser:
        yield browser


def parse(client, text):
    with pymupdf.open() as document:
        document.new_page().insert_text((40, 40), text, fontname="china-s", fontsize=10)
        result = client.post("/api/documents/resume", files={"file": ("resume.pdf", document.tobytes())})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    return result.json()


@pytest.mark.parametrize("major,task", [
    ("小学教育", "教学设计"), ("护理学", "护理记录"), ("财务管理", "银行对账"),
    ("法学", "合同审查"), ("视觉传达设计", "交互设计"), ("土木工程", "工程测量"),
    ("电子商务", "库存管理"), ("文物保护", "古籍虫蛀痕迹比对"),
])
def test_cross_discipline(client, major, task):
    data = parse(client, f"教育背景\n专业：{major}\n实习经历\n岗位：实习助理\n负责{task}，完成三轮复查。")
    assert major in data["profile"]["majors"]
    assert task in data["keywords"]
    for category in ("hr", "technical", "postgraduate"):
        questions = client.post("/api/practice/questions", json=dict(category=category, keywords=data["keywords"])).json()
        assert len(questions) == 8
        assert any(task in q["prompt"] for q in questions[:2])
        assert all("一条查询" not in q["prompt"] for q in questions)


def test_service_profile_and_local_to_ai(client, monkeypatch):
    data = parse(client, "基本信息\n姓名：测试人员\n教育背景\n专业：工商管理\n工作经历\n职位：民宿管家\n"
                 "负责客诉处理，提升好评率。\n更新房源信息，提高订单转化。\n专业技能\n熟练使用办公软件\n荣誉证书\n校级奖学金")
    profile = data["profile"]
    assert profile["roles"] == ["民宿管家"] and "提高订单转化" in profile["achievements"]
    assert "负责客诉处理" in profile["duties"] and "办公软件" in profile["skills"]
    assert profile["certificates"] == ["校级奖学金"]
    remote = MagicMock()
    monkeypatch.setattr(advisor, "OpenAI", remote)
    questions = client.post("/api/practice/questions", json=dict(category="hr", keywords=data["keywords"])).json()
    prompts = [q["prompt"] for q in questions]
    assert "民宿管家" in prompts[0] and "客诉" in prompts[0]
    assert "房源信息" in prompts[1] and "订单转化" in prompts[1]
    session = client.get("/api/week2/sample/interview").json()
    session.update(category="hr", custom_questions=prompts, resume_keywords=data["keywords"])
    result = client.post("/api/reports/review", json={"session":session}).json()
    remote.assert_not_called()
    assert [part["segment"]["title"] for part in result["score"]["segments"]] == prompts[:2]
    assert not result["advice"]["questions"]
    monkeypatch.setattr(review.settings_store, "read", lambda: AISettings(
        enabled=True, model="test", api_key="mock-key"))
    completion = remote.return_value.__enter__.return_value.chat.completions.create
    completion.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps({"questions": [prompts[0], "如何排除节假日对转化的影响？"]})))])
    enhanced = client.post("/api/reports/review", json={"session":session, "use_external": True,
                           "external_context":{"keywords":["订单转化"]}}).json()
    sent = completion.call_args.kwargs["messages"][1]["content"]
    assert "订单转化" in sent and "民宿管家" not in sent and "测试人员" not in sent
    assert len(enhanced["advice"]["enhanced_questions"]) == 1
    assert enhanced["score"] == result["score"]
