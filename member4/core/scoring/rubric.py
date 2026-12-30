"""录像行为训练量表。规则只用于练习反馈，不表示教师评分。"""
import re
from math import fsum

import numpy as np

from member4.core.scoring.content import _terms

WEIGHTS = {
    "interview": dict(gaze=25, expression=15, posture=15, movement=15, speech=30),
    "presentation": dict(gaze=20, expression=10, posture=15, movement=20, speech=35),
}


def weighted(axes, weights):
    active = [(d.score, weights[key]*d.coverage) for key,d in axes.items()
              if d.score is not None and d.coverage > 0]
    if len(active) < 3:
        return None
    return round(fsum(v*w for v,w in active)/fsum(w for _,w in active),2)


def content_checks(part):
    """可核对的文字线索。没有参考答案时不推断正确性。"""
    text = part.answer_text
    if not part.prompt_text or len(text)<24 or re.search("身份证|手持证件|可以提问|有什么疑问",part.prompt_text):
        return []
    terms = sorted(_terms(part.prompt_text) & _terms(text))
    checks = ["题干词复现 · " + ("、".join(terms[:4]) if terms else "请核对同义表达和切题程度")]
    for label, pattern in [
        ("理由或逻辑","因为|所以|因此|首先|其次|最后|原因|为了"),
        ("行动或案例","例如|比如|参与|负责|采用|设计|实习|项目"),
        ("结果或总结","结果|完成|提升|降低|总之|总结|最终|达成|验证")]:
        hit = re.search(pattern,text)
        checks.append(label+" · "+("出现“"+hit.group()+"”" if hit else "未发现明确提示词"))
    return checks


def spread(values):
    return float(np.ptp(np.percentile(values,[10,90]))) if len(values)>=20 else None


def speech_features(part, voice, seconds):
    notes = []
    pitches = [p for p,_ in voice if p]
    levels = [v for _,v in voice if v is not None]
    pitch = spread(12*np.log2(pitches)) if len(pitches)>=.35*len(voice) else None
    level = spread(levels)
    text = part.answer_text
    chars = len(re.findall("[一-龥]",text))
    speed = chars*60/seconds if seconds>=10 and chars>=20 else None
    if speed is not None:
        notes.append(f"约 {speed:.0f} 汉字/分钟（含停顿）")
    rates = [len(re.findall("[一-龥]",t.text))*60/(t.end_s-t.start_s)
             for t in part.speaker_turns or [] if t.role=="考生" and t.text and t.end_s-t.start_s>=2]
    if len(rates)>=3:
        low,high=np.percentile(rates,[25,75])
        notes.append(f"较长语句的中间一半语速 {low:.0f}–{high:.0f} 字/分钟")
    if pitch is not None:
        notes.append(f"音高跨度 {pitch:.1f} 半音")
    if level is not None:
        notes.append(f"响度跨度 {level:.1f} dB")
    fillers = len(re.findall("[呃嗯唔]+",text))
    repeats = len(re.findall(r"([一-龥]{2,6})\1+",text))
    if text:
        notes.append(f"语气词 {fillers} 处，连续重复短语 {repeats} 处")
    # 复述与强调可能是有意的，重复不直接扣分。混合音轨无法可靠归到个人。
    if part.speaker_turns is None:
        return [],notes
    points = []
    if speed is not None and 150<=speed<=330:
        points.append((8,"中文语速适中"))
    if pitch is not None and 2<=pitch<=12:
        points.append((6,"有音高变化"))
    if level is not None and 4<=level<=24:
        points.append((4,"有响度变化"))
    if speed is not None and not repeats and fillers*60/seconds<=4:
        points.append((4,"转写中少重复和填充词"))
    return points,notes


def apply(result, obs, mode):
    part = result.segment
    if part.split_method=="commentary" or part.insufficient_answer:
        return
    result.content_checks = content_checks(part)
    if part.content_ratings and part.answer_text.strip():
        result.content_score = round(sum(x*w for x,w in zip(part.content_ratings,[30,25,20,15,10]))/100,2)
        result.content_checks.append(f"内容人工评分 {result.content_score:g} 分（独立展示，不计入行为分）")
    def value(name):
        m=result.metrics.get(name)
        return m.value if m and m.coverage>=.5 else None

    for key,d in result.dimensions.items():
        if d.score is None:
            continue
        previous = d.score
        points = []
        notes = []
        def reward(cond,amount,why):
            if cond:
                points.append((amount,why))

        if key=="gaze":
            gaze,down=value("gaze_away"),value("reading_down")
            reward(gaze is not None and gaze<=.15,10,"正向注视占比高")
            reward(down is not None and down<=.08,6,"低头占比低")
            reward(obs.focus_run>=3,6,"连续正视至少 3 秒")
            reward(obs.focus_run>=3 and obs.focus_returns>=1,8,"偏离后及时回归")
        elif key=="expression":
            tension=value("facial_tension")
            reward(tension is not None and tension<=.2,10,"面部张力低")
            change=spread(obs.tensions)
            reward(change is not None and .04<=change<=.35,10,"面部张力有适度变化")
            smile=spread(obs.smiles)
            reward(smile is not None and .08<=smile<=.75,10,"亲和度有变化")
        elif key=="posture":
            for name,label,amount in [("tilted","肩线平稳",8),("slouched","肩部高度稳定",8),("swaying","身体晃动少",6)]:
                v=value(name)
                reward(v is not None and v<=.08,amount,label)
            reward(obs.steady_run>=12,8,"连续稳定至少 12 秒")
        elif key=="movement":
            active,energy=value("gesture_active"),value("gesture_energy")
            reward(obs.clean_run>=8,10,"至少 8 秒未见干扰动作")
            reward(active is not None and .04<=active<=.55,10,"出现间歇手势")
            reward(energy is not None and .02<=energy<=.35 and active is not None and active>=.04,10,"手势幅度适中")
        elif key=="speech":
            points,notes=speech_features(part,obs.voice,part.answer_duration)
            ratio=value("speaking")
            reward(ratio is not None and .55<=ratio<=.90 and not any(
                p.role=="发言中断" for p in result.pauses),8,"有停连且未见长中断")
        # 观测到的扣分按比例折入 70 分基础项，积极证据最多补 30 分。
        loss=70*(100-previous)/100
        if key=="speech" and part.speaker_turns and part.answer_duration>=20:
            rate=60*len(re.findall("[一-龥]",part.answer_text))/part.answer_duration
            if rate>360:
                loss+=min(8.,(rate-360)/10)
                notes.append("转写语速偏快，请核对断句")
        factor=min(1.,d.observed_s/10)*min(1.,d.coverage/.8)
        bonus=sum(n for n,_ in points)*factor
        d.score=round(max(0,min(100,70-loss+bonus)),2)
        reason="、".join(s for _,s in points) or "未取得足够加分证据"
        result.breakdown[key]=f"70 − {loss:.1f} + {bonus:.1f} ≈ {d.score:.1f} 分 · {reason}"
        if notes:
            result.breakdown[key]+=" · "+"，".join(notes)
    result.overall_score=None if result.subject_pending else weighted(result.dimensions,WEIGHTS[mode])
