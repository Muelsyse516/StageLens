# StageLens 组员提交指南

团队只维护 `main`。公开仓库允许任何人下载，直接推送需要协作者写入权限。没有权限时，请把 GitHub 用户名发给仓库负责人并接受邀请。已经发出的合并请求由负责人审核，无需重复提交。

## 首次下载

在原项目之外打开 PowerShell。

```powershell
git clone https://github.com/Muelsyse516/StageLens.git
cd StageLens
```

## 已有本地仓库

在原仓库中运行 `git status` 和 `git remote -v`。如果 origin 仍是本项目改名前的地址，用 `git remote set-url origin https://github.com/Muelsyse516/StageLens.git` 更新。个人 Fork 保留原地址。

如果还在旧开发分支，先保存自己的改动。运行以下命令检查是否有尚未进入主分支的提交。

```powershell
git fetch origin --prune
git log --oneline origin/main..HEAD
```

如果有输出，保留本地分支，和负责人确认哪些提交需要迁移。不要强制推送或删除自己的工作。没有独有提交且工作区干净时，按下方步骤开始。

## 每次开发前

```powershell
git switch main
git pull --ff-only origin main
```

| 成员 | 负责内容 |
| --- | --- |
| 1 | 面部、视线、校准和校准提示组件 |
| 2 | 肢体、手势、防抖和语音节奏 |
| 3 | 启动入口、后端音视频服务和面试页面 |
| 4 | 文档解析、题库、评分与复盘页面 |

将自己的源码、测试和使用说明放进相应目录。同名文件先比较差异。新增依赖写入个人 requirements_memberN.txt，并检查 requirements.txt 是否已引用。公开仓库请勿上传密钥、简历、录像、模型和虚拟环境。

## 测试与提交

按 [README](README.md) 配好环境。以下用成员 2 的两个文件举例，请替换成你实际修改的文件和提交说明。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
git status --short
git add core/audio/rhythm.py tests/test_body_smoother.py
git diff --cached --stat
git diff --cached --check
```

测试通过且暂存列表正确后执行

```powershell
git commit -m "调整长停顿检测并补充测试"
git pull --rebase origin main
git push origin main
```

如果同步时有冲突，先用 `git status` 查看文件。和组员确认内容后，用 `git add 文件路径` 标记解决，再执行 `git rebase --continue`。也可以用 `git rebase --abort` 退出本次变基。同步了新代码后重新测试，再推送。若其他组员抢先提交，重复同步和测试，不要使用强制推送。
