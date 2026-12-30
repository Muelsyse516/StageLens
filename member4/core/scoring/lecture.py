"""本地录像中的投影汇报、教师点评和现场答辩。"""
import re

import numpy as np

from member4.core.audio.speakers import embeddings, speaker_groups


def critique_features(text):
    signals = (
        r"不错|很好|欣赏|肯定|表扬|很好地|优点|值得|清晰|满意",
        r"不足|不太|不同意|不够|欠缺|问题在于|可以改|不复杂|不是很",
        r"你的|你自己|你们的|你这个|你要|你应该|建议你",
        r"内容|文章|选题|语言|思路|表达|逻辑|结构|切入|论证",
        r"我认为|我觉得|我看|其实|个人认为|我还是",
        r"我负责|我主修|我们|我个人|我的|谢谢老师|研究的|进行|系统",
    )
    return [min(3, len(re.findall(pattern, text))) for pattern in signals]


def is_commentary(lines):
    weights = [.00329836, -.75478181, 3.29375235, .49763693, 2.50969973, -2.01288372]
    votes = 0
    for i in range(0, len(lines)-3, 2):
        phrase = "".join(t for _, _, t in lines[i:i+4])
        features = critique_features(phrase)
        if features[0] + features[1] and np.dot(features, weights) > 5.79:
            votes += 1
    return votes >= 2 and votes * 2 >= (len(lines)-2)//2


def blocks(lines, duration, starts, titles, method):
    result = []
    for index, start in enumerate(starts):
        end = starts[index+1] if index+1 < len(starts) else duration
        result.append(dict(id=f"time-{index+1}", kind="slide" if method == "projection" else "question",
                           time_window=True, index=index+1, start_s=float(start), end_s=float(end),
                           title=titles[index], split_method=method,
                           answer_text="，".join(t for a, b, t in lines if start <= a < end)))
    if method == "projection":
        # 跨页长句放到时间重叠最多的画面，避免只按起始时间归入过渡页。
        for part in result:
            part["answer_text"] = ""
        for a, b, text in lines:
            part = max(result, key=lambda s: min(s["end_s"], b)-max(s["start_s"], a))
            part["answer_text"] = "，".join(filter(None, [part["answer_text"], text]))
    return result


def adapted_probability(similarity):
    return 1 / (1 + np.exp(-(19.10660997 * similarity - 8.72656529)))


def special_segments(track, lines, duration, cuts):
    if len(cuts) >= 2:
        starts = [0.] + cuts
        titles = [f"投影片段 {i+1}" for i in range(len(starts))]
        return blocks(lines, duration, starts, titles, "projection")
    if not lines or track is None:
        return []
    if is_commentary(lines):
        return blocks(lines, duration, [0.], ["教师点评参考"], "commentary")

    coach = [i for i, (_, _, text) in enumerate(lines) if re.search(r"不要紧张|你要自然|你应该先|你可以重新", text)]
    questions = [i for i, (_, _, text) in enumerate(lines)
                 if re.search(r"一个问题是|你能不能|你们.{0,12}分工|你觉得.{0,12}哪些|请答辩人", text)]
    if not coach and (not questions or not any("老师" in t for _, _, t in lines)):
        return []
    vectors = embeddings(track, lines)
    groups = speaker_groups(lines, vectors, long_probability=adapted_probability, threshold=.7)
    if len(set(groups) - {None}) < 2:
        return []
    if coach:
        coach = [i for i in coach if groups[i] and groups[i] != groups[0]]
        if not coach or not groups[0]:
            return []
        teacher = groups[coach[0]]
        if teacher == groups[0]:
            return []
        resume = next((i for i in range(coach[-1]+1, len(lines)) if groups[i] == groups[0]), None)
        if resume is None or coach[0] == 0:
            return []
        starts = [0., lines[coach[0]][0], lines[resume][0]]
        parts = blocks(lines, duration, starts, ["首次陈述", "教师现场指导", "继续陈述"], "speech")
        parts[1]["split_method"] = "commentary"
        candidate = groups[0]
        panel = {teacher}
    else:
        panel = {groups[i] for i in questions} - {None}
        replies = [g for g, (_, _, t) in zip(groups, lines) if g and g not in panel
                   and re.search(r"谢谢老师|感谢老师|我的回答|我觉得|我认为", t)]
        if not replies or not panel:
            return []
        candidate = max(dict.fromkeys(replies), key=replies.count)
        starts = [0.]
        answered = False
        for i, group in enumerate(groups):
            if group == candidate:
                answered = True
            if group in panel and answered and any(i <= q < i+3 and groups[q] == group for q in questions):
                starts.append(lines[i][0])
                answered = False
        parts = blocks(lines, duration, starts, [f"现场答辩问答 {i+1}" for i in range(len(starts))], "defense")

    for part in parts:
        if part["split_method"] == "commentary":
            continue
        prompts, answers, turns = [], [], []
        for (a, b, text), group in zip(lines, groups):
            if not part["start_s"] <= a < part["end_s"]:
                continue
            role = "待核对"
            if group == candidate:
                answers.append(text)
                role = "考生"
            elif group in panel:
                role = "提问方"
                if not answers:
                    prompts.append(text)
            turns.append(dict(start_s=a, end_s=min(b, part["end_s"]), role=role, speaker_id=group, text=text))
        part.update(prompt_text="，".join(prompts)[:2000], answer_text="，".join(answers), speaker_turns=turns)
    return parts
