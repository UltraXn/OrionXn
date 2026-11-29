import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from reviewer.remediator import check_candidate_with_oxlint, run_oxlint_diagnostics

code_with_warning = "const unused_var = 123;\n"
code_valid = "export const answer = 42;\n"
code_syntax_error = "export const answer = ;\n"

print("--- Testing run_oxlint_diagnostics ---")
diags = run_oxlint_diagnostics(code_with_warning, "sample.ts")
print(f"Diagnostics count: {len(diags)}")
for d in diags:
    print(f"  [{d.get('severity')}] {d.get('message')}")

print("\n--- Testing check_candidate_with_oxlint ---")
ok, msg = check_candidate_with_oxlint(code_valid, "sample.ts")
print(f"Valid code: ok={ok}, msg={msg}")

bad_ok, bad_msg = check_candidate_with_oxlint(code_syntax_error, "sample.ts")
print(f"Syntax error code: ok={bad_ok}, msg={bad_msg}")

assert ok is True, "Valid code must pass"
assert bad_ok is False, "Syntax error code must fail"
print("\n✅ All Oxlint integration assertions passed successfully!")
