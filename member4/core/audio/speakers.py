"""单场面试内的本地声音比对。只返回时间和角色，声纹向量留在内存中。"""
from pathlib import Path
import re

import numpy as np

from member4.core.audio.video_voice import RATE, normalize
from member4.core.scoring.content import asks_question, _SWITCH

MODEL = Path(__file__).resolve().parents[2] / "models/campplus.onnx"
QUESTION = re.compile(r"请你|请您|请问|欢迎参加|开始作答|还有吗|下一项|老师提问|你怎么看|你如何|请介绍")
ANSWER = re.compile(r"面试官.{0,4}好|我叫|我认为|我觉得|我应聘|我毕业设计|我负责|我就读|我参与|我的专业")


def same_voice_probability(similarity):
    """按已标注片段对拟合的逻辑回归，输入为单位声纹的余弦相似度。"""
    return 1 / (1 + np.exp(-(16.24005894 * similarity - 4.97584845)))


def short_turn_probability(similarity):
    """AliMeeting 四场会议的短句对校准，只在高置信边界辅助断句。"""
    return 1 / (1 + np.exp(-(20.7803544 * similarity - 6.61756639)))


def meeting_probability(similarity):
    """AliMeeting M0046 四路耳麦拟合，适用于较长的发言。"""
    return 1 / (1 + np.exp(-(44.04680956 * similarity - 17.60065447)))


def speaker_groups(lines, vectors, *, long_probability=meeting_probability, threshold=None):
    """长句建立本场声音中心，短句只匹配已有中心，不创建新人物。"""
    # 建立中心比事后匹配更严格，避免相似的两个声音在早期就被合并。
    build = meeting_probability(.60) if threshold is None else threshold
    match = meeting_probability(.55) if threshold is None else threshold
    centers = []
    members = []
    for i in sorted(range(len(lines)), key=lambda k: lines[k][0]-lines[k][1]):
        if lines[i][1]-lines[i][0] < 1.5 or not vectors[i].any():
            continue
        scores = np.asarray(centers) @ vectors[i] if centers else []
        if len(scores) and long_probability(max(scores)) >= build:
            group = int(np.argmax(scores))
            members[group].append(i)
            centers[group] = unit(vectors[members[group]].mean(axis=0))
        elif len(centers) < 12:
            centers.append(vectors[i])
            members.append([i])
    stable = [c for c, ids in zip(centers, members) if len(ids) >= 2]
    groups = [None] * len(lines)
    if not stable:
        return groups
    numbering = {}
    for i, scores in enumerate(vectors @ np.asarray(stable).T):
        best = int(np.argmax(scores))
        margin = scores[best] - max(np.delete(scores, best), default=0.)
        long_clip = lines[i][1]-lines[i][0] >= 1.5
        probability = long_probability if long_clip else same_voice_probability
        if probability(scores[best]) >= (match if long_clip else .5) and margin >= .08:
            groups[i] = numbering.setdefault(best, len(numbering)+1)
    return groups


def unit(vector):
    return vector / max(float(np.linalg.norm(vector)), 1e-8)


def embeddings(track, lines):
    import sherpa_onnx

    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(MODEL), num_threads=2, provider="cpu")
    if not MODEL.is_file() or not config.validate():
        raise FileNotFoundError(MODEL)
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
    vectors = []
    for start, end, _ in lines:
        stream = extractor.create_stream()
        clip = track[round(start * RATE):round(end * RATE)]
        if clip.size < RATE * .3:
            vectors.append(np.zeros(extractor.dim))
            continue
        stream.accept_waveform(RATE, normalize(np.nan_to_num(clip)))
        stream.input_finished()
        vectors.append(unit(np.asarray(extractor.compute(stream))) if extractor.is_ready(stream)
                       else np.zeros(extractor.dim))
    return np.array(vectors)


def classify(lines, vectors, groups=None):
    """先取明确提问与自述作参考，声音无法区分时保留原始混合音轨。"""
    questions, answers = [], []
    for i, (start, end, text) in enumerate(lines):
        if end - start < 1 or not vectors[i].any():
            continue
        if QUESTION.search(text) or _SWITCH.search(text[:36]) or asks_question(text):
            questions.append(i)
        elif ANSWER.search(text):
            answers.append(i)
    if not questions or not answers:
        return []
    groups = speaker_groups(lines, vectors) if groups is None else groups
    # 问句并不等于考官发言。排除稳定考生声音中的反问，避免污染提问方中心。
    answer_ids = {groups[i] for i in answers if groups[i] is not None}
    outside = [i for i in questions if groups[i] not in answer_ids]
    if outside and any(groups[i] is not None for i in outside):
        questions = outside
    candidate = unit(vectors[answers].mean(axis=0))
    interviewer = unit(vectors[questions].mean(axis=0))
    if candidate @ interviewer > .55 or len(answers) + len(questions) < 3:
        return []
    # 短句只作辅助，避免单个噪声片段成为角色参照。
    # 每个提问者独立建立参考，避免多位考官的声音被平均。
    question_groups = {groups[i] for i in questions if groups[i] is not None}
    answer_groups = {groups[i] for i in answers if groups[i] is not None}
    roles = []
    for i, (start, end, text) in enumerate(lines):
        own = vectors[i] @ candidate
        other = max(vectors[i] @ interviewer, max(vectors[questions] @ vectors[i]) * .85)
        role = "待核对"
        if (not vectors[i].any() or end-start < .3 or
                (groups[i] is None and i not in questions and i not in answers and
                 (end-start < .65 or abs(own-other) < .12))):
            roles.append(role)
            continue
        if groups[i] in question_groups - answer_groups and own < other + .07:
            role = "提问方"
        elif groups[i] in answer_groups - question_groups and i not in questions:
            role = "考生"
        elif i in questions or (same_voice_probability(other) > .5 and other - own > .07):
            role = "提问方"
        elif i in answers or (same_voice_probability(own) > .5 and own - other > .07):
            role = "考生"
        roles.append(role)
    return roles


def assign_roles(track, lines, segments):
    if len(lines) < 3 or not any(QUESTION.search(t) or asks_question(t) for _, _, t in lines):
        return False
    vectors = embeddings(track, lines)
    groups = speaker_groups(lines, vectors)
    roles = classify(lines, vectors, groups)
    if not roles:
        return False
    for part in segments:
        turns = []
        response = []
        prompts = []
        for (start, end, text), role, group in zip(lines, roles, groups):
            if not part["start_s"] <= start < part["end_s"]:
                continue
            turns.append(dict(start_s=start, end_s=min(end, part["end_s"]), role=role, speaker_id=group, text=text))
            if role == "考生":
                response.append(text)
            elif role == "提问方" and not response:
                prompts.append(text)
        part["speaker_turns"] = turns
        part["answer_text"] = "，".join(response)
        part["prompt_text"] = "，".join(prompts)[:2000]
        if re.search("有什么疑问|可以问我|可以提问", part["prompt_text"]):
            part["title"] = "考生反问"
        elif "海外工作" in part["prompt_text"]:
            part["title"] = "候选题 · 海外工作意向"
        if not response and part["title"].startswith("候选题"):
            part["title"] = "待核对 · 未分离出回答"
    return True
