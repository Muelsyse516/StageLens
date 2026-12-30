"""离线题库，按面试或答辩场景生成可直接使用的题单。"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Annotated
import unicodedata
import re

from pydantic import AfterValidator, Field, StringConstraints
from member4.core.documents.resume_profile import DOMAIN_TERMS


class QuestionCategory(str, Enum):
    TECHNICAL = "technical"
    HR = "hr"
    POSTGRADUATE = "postgraduate"
    DEFENSE = "defense"


@dataclass(frozen=True)
class Question:
    id: str
    prompt: str
    keywords: tuple[str, ...] = ()


def _unique_questions(questions: list[str]) -> list[str]:
    keys = {" ".join(unicodedata.normalize("NFKC", item).casefold().split()) for item in questions}
    if len(keys) != len(questions):
        raise ValueError("自填题单不能包含重复题目。")
    return questions


CustomQuestions = Annotated[
    list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]],
    Field(max_length=40), AfterValidator(_unique_questions),
]


def custom_question_set(questions: Iterable[str]) -> list[Question]:
    """为自填题单的题序生成稳定 ID。"""
    return [Question(f"custom-{index}", prompt) for index, prompt in enumerate(questions, 1)]


_QUESTIONS = {
    QuestionCategory.TECHNICAL: (
        Question("tech-01", "选一个你亲自完成的项目。输入和输出是什么？哪项技术决策由你负责？"),
        Question("tech-02", "一个接口的延迟翻倍。你会先收集哪些数据，怎样定位瓶颈并验证修复效果？", ("FastAPI", "Django", "Spring Boot", "Redis", "Node.js")),
        Question("tech-03", "请举例说明你怎样给一个包含外部依赖的模块写测试。哪些失败场景需要模拟？", ("Python", "Java", "C++", "JavaScript", "TypeScript", "Go", "Next.js")),
        Question("tech-04", "一条查询在数据量增加后明显变慢。你怎样利用执行计划判断是否需要索引？", ("SQL", "MySQL", "PostgreSQL")),
        Question("tech-05", "当模型的离线指标改善、实际效果却下降时，你会怎样检查数据和评估方法？", ("机器学习", "深度学习", "计算机视觉", "PyTorch", "大语言模型", "RAG", "Agent", "Transformer")),
        Question("tech-06", "请说一次环境差异导致的故障。如何复现问题并让同事稳定运行同一套环境？", ("Docker", "Kubernetes", "Linux", "Git")),
    ),
    QuestionCategory.HR: (
        Question("hr-01", "哪段经历最能说明你适合这个岗位？请说明当时的目标、你的行动和可核实的结果。"),
        Question("hr-02", "讲一次与队友意见不一致的经历。你如何了解分歧并推动团队做出决定？", ("项目管理", "团队协作")),
        Question("hr-03", "描述一次任务没达到预期的经历。你后来改变了什么，如何判断这个改变有效？"),
        Question("hr-04", "两项关键任务同时临近截止时，你怎样确定优先级并同步风险？", ("项目管理", "需求分析", "需求优先级")),
        Question("hr-05", "如果收到一条你不认同的反馈，你会怎样区分事实、判断和需要补问的信息？"),
        Question("hr-06", "入职后的第一个月，你会用哪些具体行动了解团队和用户，并确认自己的工作目标？", ("用户研究", "需求分析", "调研访谈")),
    ),
    QuestionCategory.POSTGRADUATE: (
        Question("pg-01", "你想研究什么问题？为什么它值得研究，你目前掌握了哪些相关方法？"),
        Question("pg-02", "介绍一篇你读过的论文。作者的主要假设是什么，有哪些证据支持或限制结论？", ("论文",)),
        Question("pg-03", "如果复现实验与论文结果不一致，你会怎样缩小排查范围？", ("机器学习", "深度学习", "Python", "PyTorch")),
        Question("pg-04", "为你感兴趣的问题设计一个小实验。如何选择基线、控制变量并确定评价指标？", ("数据分析", "A/B 测试", "计算机视觉", "消融实验", "数学建模")),
        Question("pg-05", "介绍一次需要自学新方法的经历。你怎样安排学习，并检验自己真正掌握了方法？"),
        Question("pg-06", "如果只有一个学期和有限的数据，你会怎样缩小课题范围并安排阶段目标？", ("项目管理", "用户研究")),
    ),
    QuestionCategory.DEFENSE: (
        Question("def-01", "你的项目解决了谁的什么问题？请用一个实测场景说明价值。", ("需求分析", "用户研究")),
        Question("def-02", "为什么使用现在的技术方案？请说明一个评估过的方案和决定取舍的依据。"),
        Question("def-03", "请用一次实际操作说明数据怎样穿过各个模块，哪些接口由你实现？", ("FastAPI", "Spring Boot")),
        Question("def-04", "哪组实验或测试最能支持你的结论？如何保证对照条件尽可能一致？", ("数据分析", "A/B 测试", "机器学习")),
        Question("def-05", "在输入缺失或环境异常时，系统如何处理？请举一个你已经验证的边界场景。", ("OpenCV", "MediaPipe", "Docker")),
        Question("def-06", "项目目前有哪些限制？如果多给一周，你会先改善哪一项，怎样衡量改进？"),
    ),
}

_FOLLOW_UP = {
    QuestionCategory.TECHNICAL: "你在什么场景使用过{keyword}？请说明实现要点、一项取舍和验证方法。",
    QuestionCategory.HR: "请以涉及{keyword}的一次经历为例，说明你的职责、和他人的协作方式及结果。",
    QuestionCategory.POSTGRADUATE: "如果用{keyword}开展一个研究项目，你会提出什么假设，并怎样设计对照实验？",
    QuestionCategory.DEFENSE: "你为何在项目中使用{keyword}？请指出它对应的模块，并用实验或案例说明实际作用。",
}


_PRACTICE = (
    Question("practice-01", "选一项你独立完成的专业任务，说明交付标准和关键步骤。"),
    Question("practice-02", "面对信息不足的情况，你会先核实什么？请举例说明判断依据。"),
    Question("practice-03", "举例比较两种可行的做法。你怎样权衡成本、质量和时限？"),
    Question("practice-04", "讲一次发现流程偏差的经历。你如何定位原因、修正并复查？"),
    Question("practice-05", "哪项专业规范影响过你的决定？你如何向非专业人员解释它？"),
    Question("practice-06", "你用哪些记录或反馈验证工作效果？如何排除其他因素的影响？"),
)

# 仅引用实际命中的关键词，避免虚构岗位、项目或量化成绩。
_SCENARIOS = (
    (("客诉处理",), "请还原一次客诉处理过程。你如何核实情况、协调解决方案，并确认客人是否满意？"),
    (("订单转化",), "你怎样定义订单转化率？如果同期客流也在变化，你如何判断自己的措施是否有效？"),
    (("教学设计",), "请举一个教学设计实例。你如何发现学生的理解偏差，又怎样验证调整后的效果？"),
    (("家校沟通",), "家校沟通中出现意见分歧时，你如何澄清双方关切并跟进约定？"),
    (("护理记录",), "请用不涉及患者身份的例子说明，你如何发现并复核护理记录中的遗漏？"),
    (("健康宣教",), "你如何根据听众的理解程度调整健康宣教内容？怎样确认对方理解了要点？"),
    (("财务核对", "银行对账", "成本核算"), "在{term}中遇到数字不一致时，你会从哪些凭证开始排查？如何留存复核记录？"),
    (("合同审查", "法律检索"), "在{term}中，你怎样核实适用条件，并向业务人员解释仍存在的风险？"),
    (("交互设计", "品牌设计", "视觉传达设计"), "以{term}为例，哪条用户反馈改变了你的方案？你怎样判断修改有效？"),
    (("机械设计", "质量检测", "工程测量"), "在{term}中如何区分测量误差与真实偏差？你采取过哪些复核步骤？"),
    (("库存管理", "供应链管理"), "在{term}中遇到供需突变，你会先看哪些数据？如何权衡缺货和积压？"),
    (("活动策划", "线上平台运营", "新媒体运营"), "以一次{term}为例，你负责哪一环？如何区分团队成果和个人贡献？"),
)
_DOMAIN_KEYS = {k.casefold() for k in DOMAIN_TERMS}
_TECH_KEYS = {k.casefold() for q in _QUESTIONS[QuestionCategory.TECHNICAL] for k in q.keywords}


def _practice_followups(category, labels):
    topics = [v for k, v in labels.items() if k in _DOMAIN_KEYS or (
        re.fullmatch(r"[\u4e00-\u9fff]{3,22}", v) and k not in _TECH_KEYS
    )]
    if not topics:
        return []
    chosen = {}
    if category in {QuestionCategory.HR, QuestionCategory.TECHNICAL}:
        for terms, prompt in _SCENARIOS:
            term = next((t for t in terms if t in topics), None)
            if term:
                if term == "客诉处理" and "民宿管家" in topics:
                    prompt = "请回忆一次担任民宿管家时的客诉处理经历。你如何核实情况、协调解决方案，并确认客人是否满意？"
                if term == "订单转化" and "房源信息" in topics:
                    prompt = "更新房源信息后，" + prompt
                if category == QuestionCategory.TECHNICAL:
                    prompt = {
                        "客诉处理": "请设计一套客诉处理流程。如何划分紧急程度、制定升级条件，并记录每一步的处理结果？",
                        "订单转化": "分析订单转化时，应如何选择分母和统计周期？怎样区分房价、渠道与季节变化的影响？",
                    }.get(term, "以{term}为例，你如何制定操作标准？选一个容易出错的步骤，说明检查和纠偏方法。")
                chosen[term] = prompt.format(term=term)
    # 对词表之外的原文短语也可追问，优先使用具体任务。
    for topic in topics:
        if topic in chosen:
            continue
        prompt = _FOLLOW_UP[category]
        if category == QuestionCategory.TECHNICAL:
            prompt = "围绕{keyword}，请说明你采用的专业方法、一个容易出错的环节和复核办法。"
        elif category == QuestionCategory.POSTGRADUATE:
            prompt = ("围绕{keyword}，你会提出什么可检验的研究问题？如何收集证据？" if not chosen else
                      "研究{keyword}时，怎样选择比较对象并控制可能影响结论的因素？")
        elif category == QuestionCategory.HR and topic.endswith(("率", "时长", "耗时", "周期", "成本", "效率")):
            prompt = "你如何衡量{keyword}的变化？请说明基准、统计周期以及哪些变化能归因于你的工作。"
        elif category == QuestionCategory.HR and chosen:
            prompt = "在{keyword}相关经历中，你遇到过什么困难？请说明你的处理步骤和可核实的结果。"
        chosen[topic] = prompt.format(keyword=f"「{topic}」")
    return list(chosen.items())


def build_question_set(
    category: QuestionCategory | str,
    resume_keywords: Iterable[str] = (),
    *,
    limit: int = 8,
) -> list[Question]:
    """优先安排与简历相关的题目，再补齐对应场景的基础题目。"""
    if limit < 0:
        raise ValueError("limit 必须大于或等于 0。")
    category = QuestionCategory(category)
    keyword_labels = {}
    for raw in resume_keywords:
        label = " ".join(unicodedata.normalize("NFKC", raw).split())
        if label:
            keyword_labels.setdefault(label.casefold(), label)

    professional = any(k in _DOMAIN_KEYS or re.fullmatch(r"[\u4e00-\u9fff]{3,22}", k) for k in keyword_labels)
    use_practice = category == QuestionCategory.TECHNICAL and professional and not _TECH_KEYS.intersection(keyword_labels)
    questions = sorted(
        _PRACTICE if use_practice else _QUESTIONS[category],
        key=lambda question: -sum(keyword.casefold() in keyword_labels for keyword in question.keywords),
    )
    relevant = {keyword.casefold() for question in questions for keyword in question.keywords}
    pairs = [(label, _FOLLOW_UP[category].format(keyword=f"「{label}」"))
             for key, label in keyword_labels.items() if key in relevant]
    if category != QuestionCategory.DEFENSE and len(pairs) < 2:
        for label, prompt in _practice_followups(category, keyword_labels):
            if label.casefold() not in relevant:
                pairs.append((label, prompt))
    tailored = [
        Question(
            f"{category.value}-resume-{index}",
            prompt,
            (label,),
        )
        for index, (label, prompt) in enumerate(pairs[:2], start=1)
    ]
    return (tailored + questions)[:limit]
