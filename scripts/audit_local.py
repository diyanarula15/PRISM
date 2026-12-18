"""Offline source/dependency checks. Records metadata, never matched secret values."""
import ast
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'.git', '.venv', 'node_modules', 'dist', '__pycache__', 'audit'}
PATTERNS = {
    'aws_access_key': re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'),
    'private_key': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    'github_token': re.compile(r'\bgh[pousr]_[A-Za-z0-9]{30,}\b'),
    'provider_token_shape': re.compile(r'\bsk-(?:proj-)?[A-Za-z0-9_-]{30,}\b'),
}
report = {'scope': 'offline source heuristic and installed dependency consistency; not a vulnerability advisory scan',
          'source_files_scanned': 0, 'secret_pattern_findings': [], 'sql_dynamic_calls': [],
          'unsafe_source_constructs': [], 'pip_audit_installed': bool(importlib.util.find_spec('pip_audit'))}
for path in ROOT.rglob('*'):
    rel = path.relative_to(ROOT)
    if any(part in SKIP for part in rel.parts) or not path.is_file():
        continue
    if path.suffix not in {'.py', '.js', '.jsx', '.json', '.yaml', '.yml', '.toml', '.md', '.sh'} and not path.name.startswith('.env'):
        continue
    source = path.read_text(errors='replace')
    report['source_files_scanned'] += 1
    for kind, pattern in PATTERNS.items():
        for match in pattern.finditer(source):
            report['secret_pattern_findings'].append({'file': str(rel), 'line': source.count('\n', 0, match.start()) + 1, 'pattern': kind})
    if path.suffix == '.py' and 'backend/app/' in str(rel):
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ''
                if name in {'eval', 'exec'}:
                    report['unsafe_source_constructs'].append({'file': str(rel), 'line': node.lineno, 'call': name})
                if name in {'execute', 'executemany', 'executescript'} and node.args and not isinstance(node.args[0], ast.Constant):
                    report['sql_dynamic_calls'].append({'file': str(rel), 'line': node.lineno, 'expression': ast.unparse(node.args[0])})
lock = json.loads((ROOT / 'frontend/package-lock.json').read_text())
report['direct_frontend_versions'] = {name: lock['packages'].get('node_modules/' + name, {}).get('version')
    for name in ('react', 'react-dom', 'three', 'vite', 'vitest', '@vitejs/plugin-react')}
report['lockfile_package_count'] = len(lock.get('packages', {}))
result = subprocess.run([str(ROOT / '.venv/bin/python'), '-m', 'pip', 'check'], capture_output=True, text=True)
report['pip_check'] = {'exit_code': result.returncode, 'output': (result.stdout + result.stderr).strip()}
report['python_runtime_dependencies'] = {name: importlib.metadata.version(name) for name in ('fastapi', 'starlette', 'pydantic', 'uvicorn')}
report['npm_advisory_scan'] = {'status': 'not_verified', 'initial_attempt': 'sandbox DNS failure',
    'escalated_attempt': 'automatic approval rejected disclosure of dependency-tree metadata to npm advisory service; no retry or workaround'}
(ROOT / 'audit/security_local.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
