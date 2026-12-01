"""KnowledgeGuard AI — MCP 工具（耘卉）。讓 kg_tools 裡的程式都能 import repo 最外層的 verification_agent、kg_core。"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
