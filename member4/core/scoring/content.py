"""本地中文题干识别和可核对的回答结构提示。"""
import re


_SWITCH = re.compile(r"(?:第[一二三四五六七八九十\d]+|下一)(?:项|道题|个问题)|接下来.{0,6}提问")
_ASK = re.compile(r"请(?:问|你|您|简单|简要|具体|结合|谈谈|介绍|说明|描述|解释|分享)|能否.{0,5}(?:谈|说|介绍)|你(?:如何看|怎么看|为什么|觉得.{1,10}吗)")
_REPLY = re.compile(r"^(?:嗯|呃|啊|那|好|这个|好的)*我(?:的|是|认为|觉得|想|在|们|曾|叫|会)")
_TOPIC = re.compile(r"自我介绍|毕业设计|项目经历|职业规划|团队合作|职业目标|研究方向|实习经历|岗位职责|技术方案|专业背景|主营业务|工作地点|单位的地点|薪资待遇|入职时间|加班|出差")
_STOP = set("请你 请问 你看 你怎 怎么 什么 如何 介绍 谈谈 一下 这个 那个 你们 我们 主要 的是 可以 就是 觉得 认为 简单 回答 自己 你的 一个 一些 方面 问题 下面 还有 下一 一项 有的".split())


# 口语面试中经常省略“请问”，限定提问对象以免把考生反问当成新题。
_INTERVIEW = re.compile(
    r"有什么(?:了解|想法|看法|认识|疑问)|[你您](?:是否|了解吗|刚才.{0,22}吗|能接受|能否接受)"
    r"|[你您]对.{1,20}(?:怎么看|了解多少|熟悉吗)"
)


def asks_question(text):
    return bool(_ASK.search(text[:20]) or _INTERVIEW.search(text[:36]))


def _terms(text):
    return {m.lower() for m in re.findall(r"[a-zA-Z][a-zA-Z0-9+#.]+",text)} | {
        t for t in re.findall(r"(?=([\u4e00-\u9fff]{2}))",text)
        if t not in _STOP and not any(c in t for c in "呃嗯啊的了我你那这请是呢吗")}


def feedback(prompt,answer):
    if "身份证" in prompt or "手持证件" in prompt:
        return ["可能是身份核验环节，建议核对视频，分享报告前请遮盖证件信息。"]
    if not answer:
        return ["没有足够的回答转写，请回放确认。"]
    tips = []
    if prompt:
        matched = sorted(_terms(prompt) & _terms(answer))
        if re.search(r"有什么疑问|可以问我|可以提问", prompt):
            return ["这是反问环节。可以先确认岗位职责和考核方式，再就最关心的条件逐项提问。"]
        if "自我介绍" in prompt and not re.search(r"刚才|之前|自我介绍[里中]", prompt):
            markers = [title for title,pattern in [("背景","就读|毕业|专业|工作经验"),("经历","参与|实习|负责|担任|项目|做过"),("岗位","岗位|应聘|职位")] if re.search(pattern,answer)]
            tips.append("自我介绍涉及" + "、".join(markers) + "。" if markers else "建议补充个人背景、相关经历和应聘方向。")
        elif matched:
            tips.append("回答复现题干词「"+"、".join(matched[:5])+"」，请核对是否回答了每个要求。")
        else:
            tips.append("未找到明确的题干词复现。先核对转写或同义表达，再检查是否直接回应了问题。")
    if len(answer) >= 24:
        cues = [label for label,pattern in [
            ("观点","认为|觉得|观点|我选择|我的结论"),
            ("顺序","首先|其次|第一|第二|最后|然后|之后"),
            ("理由","因为|理由|原因|由于|因此|所以|为了"),
            ("举例或行动","例如|比如|举个|负责|采用|实现|设计|参与|做过"),
            ("结果","最终|结果|提升|降低|完成|获得|达成|提高|减少|总结|总之|综上")]
            if re.search(pattern,answer)]
        tips.append("表达线索有"+"、".join(cues)+"。" if cues else "未找到清晰的结构提示词，可先说结论再解释。")
        if "理由" not in cues and "举例或行动" not in cues:
            tips.append("可以补一句原因，或用一个具体事例支撑观点。")
        if "结果" not in cues and "举例或行动" in cues:
            tips.append("已提到行动，可补充实际结果、验证方式或局限。")
    return tips


def split_video(lines, duration):
    # 同一问题可能横跨多条短句。合并连续追问提示，保留开场。
    prompts = []
    for i,(start,end,text) in enumerate(lines):
        if not (_SWITCH.search(text[:36]) or asks_question(text)
                or re.search(r"下一个.{0,8}(?:抽取|回答|提问)", text[:24])):
            continue
        quick_followup = prompts and any(
            re.match(r"^(?:啊|嗯|呃)*(?:是的|可以|愿意|服从|没问题|我认为|我觉得)", reply)
            for _, _, reply in lines[prompts[-1]+1:i])
        if duration-start < 2 or (prompts and start-lines[prompts[-1]][0] < 10 and not quick_followup):
            continue
        prompts.append(i)
    if not prompts:
        bounds = [0.]
        while duration-bounds[-1] > (65 if lines else 60):
            target = bounds[-1]+60
            candidates = [a for a,b,_ in lines if abs(a-target)<=10 and duration-a>=5]
            bounds.append(min(candidates,key=lambda x:abs(x-target)) if candidates else target)
    else:
        bounds = [0.] + [float(lines[i][0]) for i in prompts if lines[i][0]>=16]
    segments = []
    for n,(a,b) in enumerate(zip(bounds,bounds[1:]+[duration]),1):
        turns = [(x,z) for x,y,z in lines if a<=x<b]
        hits = [i for i in prompts if a<=lines[i][0]<b]
        prompt = ""
        body = turns
        title = "按语音停顿分段" if not prompts else "开场"
        if hits:
            q = lines[hits[0]][0]
            j = next(i for i,(x,z) in enumerate(turns) if x==q)
            k = j+1
            if "怎么看" in turns[j][1] and len(turns[j][1])<10:
                j = max(0,j-2)
            while (k < len(turns) and turns[k][0]-q < 9
                   and not _REPLY.match(turns[k][1])
                   and not re.match(r"^[嗯呃啊]*(?:好的|我毕业|我设计|我负责|本人)", turns[k][1])
                   and not re.search(r"怎么看|吗$|自我介绍|是否|还是有|身份证", turns[k-1][1])):
                k += 1
            prompt = "，".join(t for _,t in turns[j:k])
            body = turns[k:]
            topic = _TOPIC.search(prompt)
            if "身份证" in prompt or "手持证件" in prompt:
                title = "流程 · 身份核验"
            elif not body:
                title = "待核对 · 未分离出回答"
            else:
                title = "候选题 · " + (topic.group() if topic else "观点讨论" if "怎么看" in prompt else "提问")
        segments.append(dict(id=f"time-{n}",kind="question",index=n,start_s=a,end_s=b,time_window=True,
            **(dict(title=title, prompt_text=prompt, answer_text="，".join(z for _,z in body),
                    split_method="prompt" if prompts else "speech") if lines else {})))
    return segments
