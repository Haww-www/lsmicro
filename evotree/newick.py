#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
newick.py —— 极简 Newick 工具（只做后端需要的叶名提取）

为什么不用 BioPython
    这里只需要「从 Newick 里取出叶名」，用来和 metadata.tsv 的样本名对齐；
    引入 BioPython 会多一个依赖，而且 IQ-TREE 输出的 Newick 很简单，手写解析够用。

支持的形式
    (A:0.1,B:0.2)95:0.5;          带分支长度、内部节点支持值
    ('weird name':0.1,C);         带引号的特殊叶名（'' 表示转义的单引号）
    [&R](A,B);                   根注释 / 方括号注释（直接跳过）

注意
    这不是完整的 Newick 实现：不做拓扑校验，也不返回树结构，
    只保证「叶名顺序正确、不把内部节点标签当成叶名」。
"""

from __future__ import annotations


def extract_leaves(newick: str) -> list[str]:
    """
    从 Newick 字符串里提取叶节点名。

    处理：引号名、[&R] 之类方括号注释、分支长度、内部节点 bootstrap 值。
    遇到右括号后的 token 是内部节点标签，不计入叶名。
    """
    text = (newick or "").strip()
    leaves: list[str] = []
    index = 0
    length = len(text)
    after_close = False  # 上一次遇到 ')'：紧随其后的 token 是内部节点标签而不是叶名

    while index < length:
        char = text[index]

        if char.isspace():
            index += 1
            continue

        if char == "[":
            close = text.find("]", index)
            index = length if close == -1 else close + 1
            continue

        if char == "(":
            index += 1
            after_close = False
            continue

        if char in ",;":
            index += 1
            after_close = False
            continue

        if char == ")":
            index += 1
            after_close = True
            continue

        if char == ":":
            # 分支长度：一直读到分隔符为止
            index += 1
            while index < length and text[index] not in ",);[":
                index += 1
            continue

        start = index
        quoted = char in "'\""
        if quoted:
            quote_char = char
            index += 1
            while index < length:
                if text[index] == quote_char:
                    if index + 1 < length and text[index + 1] == quote_char:
                        index += 2       # '' 是转义后的单引号
                        continue
                    index += 1
                    break
                index += 1
        else:
            while index < length and text[index] not in "(),:;[]" and not text[index].isspace():
                index += 1

        raw = text[start:index]
        name = raw[1:-1] if quoted and len(raw) >= 2 else raw.strip()
        if name and not after_close:
            leaves.append(name)
        after_close = False

    return leaves
