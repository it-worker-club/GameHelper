from django.test import SimpleTestCase
from apps.proposals.parser import anchor_document, detect_input_type, format_anchored_for_prompt


class ParserTests(SimpleTestCase):
    def test_detect_and_anchor_pitch(self):
        pitch = "做一个有记忆的魔法合租经营游戏，房东调停租客夜间冲突并观察次日变化。"
        self.assertEqual(detect_input_type(pitch), "pitch")
        itype, sections = anchor_document(pitch)
        self.assertEqual(itype, "pitch")
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]["id"], "PITCH")
        self.assertIn("魔法合租", sections[0]["text"])

    def test_anchor_markdown_headings(self):
        gdd = """# 魔法合租屋

## 核心卖点
玩家扮演奇幻公寓房东管理租客。

## 核心玩法
每晚触发一次租客冲突，房东做决策。

## 美术与工期
2 人团队 14 天做 Web 白盒版。
"""
        itype, sections = anchor_document(gdd)
        self.assertEqual(itype, "gdd")
        self.assertEqual(len(sections), 3)
        self.assertEqual([s["id"] for s in sections], ["SEC-01", "SEC-02", "SEC-03"])
        self.assertEqual(sections[0]["heading"], "核心卖点")
        formatted = format_anchored_for_prompt(sections)
        self.assertIn("[SEC-02] 核心玩法", formatted)

    def test_anchor_plain_paragraphs_without_headings(self):
        text = (
            "第一段说明核心循环：玩家每回合需要在三十秒内辨别顾客异常并决定是否放行。\n\n"
            "第二段说明内容量规划：首版打算做四十个顾客和十二条规则，且包含多种结局分支。\n\n"
            "第三段说明团队约束：总共两名开发者，十四天内需要交付网页可试玩版本，没有专职原画。"
        )
        itype, sections = anchor_document(text)
        self.assertEqual(itype, "gdd")
        self.assertEqual(len(sections), 3)
        self.assertEqual(sections[2]["id"], "SEC-03")
