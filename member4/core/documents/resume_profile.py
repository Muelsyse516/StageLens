"""从文字层提取可供本地面试使用的专业、经历及原文短语。"""
from dataclasses import dataclass
import re


DOMAIN_TERMS = {
    term: (term,) for term in """
    工商管理 酒店管理 旅游管理 市场营销 会计学 财务管理 人力资源管理 商务谈判
    民宿管家 入住办理 客诉处理 好评率 线上平台运营 房源信息 订单转化 客户沟通
    物资采购 台账登记 财务核对 活动策划 市场分析报告 志愿服务 办公软件 数据统计
    电子商务 直播运营 选品 店铺运营 内容运营 广告投放 用户增长 供应链管理 库存管理
    金融学 金融分析 风险管理 审计 财务报表 成本核算 银行对账 预算管理
    教育学 学前教育 小学教育 教学设计 课堂管理 家校沟通 课程开发 学情分析
    护理学 临床医学 药学 临床护理 健康宣教 护理记录 病历管理 康复治疗
    法学 法律检索 合同审查 案件分析 新闻学 新闻采编 文案策划 新媒体运营
    汉语言文学 英语翻译 同声传译 视觉传达设计 平面设计 用户体验 交互设计 品牌设计
    机械设计 电气自动化 电气工程 土木工程 工程造价 质量检测 建筑设计 工程测量
    材料科学 环境工程 环境监测 化学分析 食品科学 农学 心理学 问卷设计
    AutoCAD SolidWorks MATLAB SPSS Stata Excel Figma Photoshop
    """.split()
}
DOMAIN_TERMS.update({
    "客诉处理": ("客诉处理", "投诉处理", "处理客诉", "处理客户投诉"),
    "订单转化": ("订单转化", "下单转化"),
    "线上平台运营": ("线上平台运营", "线上运营", "平台运营"),
    "市场营销": ("市场营销", "Marketing"),
    "工商管理": ("工商管理", "Business Administration"),
    "教学设计": ("教学设计", "教案设计", "教学方案设计"),
})


@dataclass(frozen=True)
class ResumeProfile:
    majors: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    duties: tuple[str, ...] = ()
    achievements: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    certificates: tuple[str, ...] = ()


_TASK = re.compile(r"^(?:主要|独立|协助|配合|参与|主导|负责|承担|组织|完成|设计|开发|编写|撰写|实施|跟进|维护|开展|制作|策划|搭建|优化|管理|执行|整理|分析|更新|回复|检查|协调)+")
_RESULT = re.compile(r"^(?:使|将|实现|节省|提高|提升|降低|减少|缩短|增长|增加|获得|获评|达到|改善|保障|增强)|\d+(?:\.\d+)?\s*[%万项人次份套笔件篇]")
_PRIVATE = re.compile(r"@|https?://|www\.|\d{7,}|姓名|电话|住址|邮箱|身份证|联系方式|出生|政治面貌|性别|民族")
_FIELD = re.compile(r"^(?:所学)?(专业|职位|岗位|职务|工作职责|职责|工作内容|成果|业绩|major|position|role)\s*[:：]\s*(.+)", re.I)


def _unique(items, limit):
    return tuple(dict.fromkeys(item for item in items if item))[:limit]


def parse_profile(text, heading, patterns):
    majors, roles, duties, results, skills, certificates, phrases = [], [], [], [], [], [], []
    section = ""
    for raw in text.splitlines():
        line = raw.strip().lstrip("•●▪■◆·*—- ").strip()
        if not line:
            continue
        match = heading.match(line)
        if match:
            title = match[0].lower()
            if re.search("荣誉|证书|获奖|award|honor|certificat", title):
                section = "cert"
            elif match["evidence"]:
                section = "experience"
            elif re.search("教育|education", title):
                section = "education"
            elif re.search("技能|skill", title):
                section = "skills"
            else:
                section = ""
            line = line[match.end():].lstrip(" :：|-")
        if not line or _PRIVATE.search(line):
            continue
        field = _FIELD.match(line)
        name = ""
        if field:
            name, line = field[1].lower(), field[2]
            if name in {"专业", "major", "职位", "岗位", "职务", "position", "role"}:
                target = majors if name in {"专业", "major"} else roles
                target.append(re.split(r"\s{2,}|[,，;；|]", line)[0][:40].strip())
                if target is roles:
                    section = "experience"
                continue
            section = "experience"
            if name in {"成果", "业绩"}:
                results.append(line[:120])
        if section == "cert":
            certificates.append(line[:80])
        elif section == "skills":
            skills.extend(k for k, p in patterns.items() if p.search(line))
            for part in re.split("[、,，;；。/]", line):
                item = re.sub(r"^(?:熟练使用|熟练掌握|熟悉|精通|掌握|擅长|熟练)", "", part.strip())
                if re.fullmatch(r"[\w+#. -]{2,18}", item) and not re.search("具备|能力|思维|等专业|可完成|意识|流畅", item):
                    skills.append(item)
        elif section in {"education", "experience"}:
            columns = re.split(r"\s{2,}|[|｜]", line)
            if len(columns) == 1 and re.search(r"^(?:\d{3})|(?:大学|公司|学院)\s+", line):
                columns = line.split()
            if len(columns) >= 2:
                last = columns[-1].strip()
                if re.fullmatch(r"[\w +.#-]{2,30}", last) and not re.search(r"大学|学院|公司|^\d", last):
                    if section == "education":
                        major = re.sub(r"\s*(?:本科|学士|硕士|博士|专科)$", "", last)
                        majors.append(major or columns[-2].strip())
                    elif not _TASK.match(last) and not re.search(r"年|月|在读|至今", last):
                        roles.append(last)
                    continue
            if section == "education":
                if not re.search(r"课程|[，、,。]", line):
                    majors.extend(k for k in DOMAIN_TERMS if k in line)
                continue
            if re.fullmatch(r"[\u4e00-\u9fff]{2,16}(?:专员|助理|工程师|实习生|管家|教师|护士|经理|设计师|顾问)", line):
                roles.append(line)
                continue
            for part in re.split(r"[，,。；;]", line):
                part = part.strip()
                if not part:
                    continue
                if _RESULT.search(part) and not re.search("能力|意识|习惯", part):
                    results.append(part[:120])
                    metric = re.search(r"(?:提高|提升|降低|减少|缩短|增长|增加|改善)([\u4e00-\u9fff]{2,12})(?=\d|$)", part)
                    if metric and not any(p.search(metric[1]) for p in patterns.values()):
                        phrases.append(metric[1])
                action = _TASK.match(part)
                if action or name in {"工作职责", "职责", "工作内容"}:
                    duties.append(part[:120])
                    for phrase in re.split("、|以及|及|与", part[action.end() if action else 0:]):
                        phrase = phrase.strip()
                        if re.fullmatch(r"[\w+#. -]{3,22}", phrase) and not re.search(r"\d{3}|公司|同学|老师|能力|意识|本人", phrase):
                            if not any(p.fullmatch(phrase) for p in patterns.values()):
                                phrases.append(phrase)
    profile = ResumeProfile(*(_unique(items, 12) for items in (majors, roles, duties, results, skills, certificates)))
    return profile, _unique(phrases, 8)
