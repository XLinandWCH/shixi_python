# -*- coding: utf-8 -*-
"""AI 内容生成层：日报 / 周报 / 月报正文。"""

from .writer import DEFAULT_MODEL, AgentError, generate

__all__ = ["AgentError", "DEFAULT_MODEL", "generate"]
