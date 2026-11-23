---
title: AST Documentation Inventory
status: mapped
owner: harness-docs-architect
---

# AST Documentation Inventory

## Responsibilities
- Scoped AST coverage audit on dock service: `{'scanned_root': 'D:/GitHub/projects/Brain Harness/src/harness/services/dock', 'total_modules': 8, 'modules_with_docstring': 8, 'total_symbols': 21, 'documented_symbols': 33, 'overall_coverage_pct': 66.25, 'min_passing_score': 80.0, 'passed': False, 'missing_docs': ['src/harness/services/dock/execution_mixin.py', 'src/harness/services/dock/manifest.py', 'src/harness/services/dock/models.py', 'src/harness/services/dock/protocols.py', 'src/harness/services/dock/safety.py', 'src/harness/services/dock/service.py', 'src/harness/services/dock/store.py', 'src/harness/services/dock/__init__.py'], 'modules': [{'module_path': 'src/harness/services/dock/execution_mixin.py', 'module_name': 'execution_mixin', 'has_module_docstring': True, 'total_symbols': 0, 'documented_symbols': 0, 'dedicated_doc_path': None, 'coverage_pct': 40.0}, {'module_path': 'src/harness/services/dock/manifest.py', 'module_name': 'manifest', 'has_module_docstring': True, 'total_symbols': 2, 'documented_symbols': 2, 'dedicated_doc_path': None, 'coverage_pct': 70.0}, {'module_path': 'src/harness/services/dock/models.py', 'module_name': 'models', 'has_module_docstring': True, 'total_symbols': 15, 'documented_symbols': 15, 'dedicated_doc_path': None, 'coverage_pct': 70.0}, {'module_path': 'src/harness/services/dock/protocols.py', 'module_name': 'protocols', 'has_module_docstring': True, 'total_symbols': 1, 'documented_symbols': 7, 'dedicated_doc_path': None, 'coverage_pct': 100.0}, {'module_path': 'src/harness/services/dock/safety.py', 'module_name': 'safety', 'has_module_docstring': True, 'total_symbols': 1, 'documented_symbols': 1, 'dedicated_doc_path': None, 'coverage_pct': 70.0}, {'module_path': 'src/harness/services/dock/service.py', 'module_name': 'service', 'has_module_docstring': True, 'total_symbols': 2, 'documented_symbols': 8, 'dedicated_doc_path': None, 'coverage_pct': 100.0}, {'module_path': 'src/harness/services/dock/store.py', 'module_name': 'store', 'has_module_docstring': True, 'total_symbols': 0, 'documented_symbols': 0, 'dedicated_doc_path': None, 'coverage_pct': 40.0}, {'module_path': 'src/harness/services/dock/__init__.py', 'module_name': '__init__', 'has_module_docstring': True, 'total_symbols': 0, 'documented_symbols': 0, 'dedicated_doc_path': None, 'coverage_pct': 40.0}]}`
- `doc-builder inspect` symbol metadata keys: `['code_examples', 'docstring', 'docstring_format', 'object_path', 'parameters', 'return_type', 'signature_str']`

## Dependencies
- Reference conventions: [../_shared/voice.md](../_shared/voice.md)

## Check
Rebuild `objects/_index.md` cleanly.
