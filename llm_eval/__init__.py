"""llm-eval-harness: YAML test cases, deterministic + LLM-judge graders, HTML reports."""
from .cases import Check, EvalCase, Suite, SuiteError, load_suite, parse_suite
from .graders import GRADERS, Grade, GradeContext, grader
from .models import ClaudeJudge, ClaudeModel, HeuristicJudge, MockModel, resolve
from .runner import CaseResult, RunResult, compare, run_suite

__version__ = "0.1.0"
__all__ = ["Check", "EvalCase", "Suite", "SuiteError", "load_suite", "parse_suite", "GRADERS", "Grade",
           "GradeContext", "grader", "ClaudeJudge", "ClaudeModel", "HeuristicJudge", "MockModel", "resolve",
           "CaseResult", "RunResult", "compare", "run_suite"]
