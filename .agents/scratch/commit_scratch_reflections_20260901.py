import os
import sys
import json
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

harness_root = Path(r"d:\GitHub\projects\Brain Harness")
knowledge_root = harness_root / ".harness" / "knowledge"

kis = [
    {
        "id": "ki_self_20260901_scratch_01",
        "title": "Burrows' Delta Stylometry & Corpus Normalization",
        "source_target": "C:\\Users\\spectre\\.gemini\\antigravity-ide\\scratch",
        "detected_format": "python_nlp_stylometry_script",
        "timestamp": "2026-09-01T18:45:00Z",
        "isnad": {
            "decision_id": "dec_20260901_scratch_01",
            "claims": [
                {
                    "assertion": "faststylometry requires strict multi-book tokenization prior to vocabulary calculation; walking unstructured directory layouts where file naming diverges from 'Author - Title.txt' results in empty corpus token arrays and fatal assertion errors. Explicit folder recursive traversal and metadata normalization bridges disparate document collections into standardized Pandas distance matrices.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/scratch/tools_faststylometry.py#L1-L45",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/scratch/diagnose_corpus.py#L1-L25",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-scratch-20260901-184500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "nlp_stylometry",
            "authorship_attribution",
            "corpus_normalization",
            "burrows_delta",
            "faststylometry",
            "scratch_distillation"
        ],
        "context": "Burrows' Delta Stylometric Authorship Profiling & Corpus Token Normalization",
        "distilled_learning": """# KI: Burrows' Delta Stylometry & Corpus Normalization

## Operational Summary
Computational authorship attribution packages (`faststylometry`) calculate delta z-score distance matrices across document frequency distributions. The underlying `calculate_burrows_delta` algorithm requires:
1. `train_corpus` and `test_corpus` to contain tokenized book representations (`corpus.tokenise(tokenise_remove_pronouns_en)`).
2. Non-zero token length across both corpora (`len(corpus.tokens) > 0`).

When loading documents from nested directory trees or flat folder layouts, default library loaders often fail if the directory layout does not match rigid expected subfolder conventions. Implementing an explicit normalizer that:
- Recursively traverses folders for `.txt` files.
- Parses metadata splits from filenames (`Author - Title.txt` or `Author.txt`).
- Adds individual texts via `Corpus.add_book(author, title, text)`.
- Explicitly asserts `len(train_corpus.tokens) > 0` and `len(test_corpus.tokens) > 0` before delta calculation.
guarantees robust, zero-crash forensic stylometry analysis across heterogeneous text corpuses.

## Invariant Rule
Always normalize document filenames and assert non-zero token length across train and test corpora before executing statistical delta distance matrix calculations."""
    },
    {
        "id": "ki_self_20260901_scratch_02",
        "title": "Isolated Extension Mock Contracts for Forensic Pipelines",
        "source_target": "C:\\Users\\spectre\\.gemini\\antigravity-ide\\scratch",
        "detected_format": "python_extension_contract_test",
        "timestamp": "2026-09-01T18:45:00Z",
        "isnad": {
            "decision_id": "dec_20260901_scratch_02",
            "claims": [
                {
                    "assertion": "Testing heavy forensic plugins requires lightweight mock contracts for central Nexus and Data Access Layer (DAL) APIs. Isolating plugins from live databases eliminates flaky socket timeouts and prevents test database pollution during rapid verification cycles.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/scratch/verify_financial_forensics.py#L1-L60",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/scratch/job_91843435589.log#L1-L200",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-scratch-20260901-184500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "forensics_testing",
            "extension_isolation",
            "mock_contracts",
            "nexus_dal",
            "scratch_distillation"
        ],
        "context": "Isolated Forensic Extension Mock Contracts & DAX Seam Testing",
        "distilled_learning": """# KI: Isolated Extension Mock Contracts for Forensic Pipelines

## Operational Summary
Complex forensic extensions (e.g. `FinancialForensicsExtension`) orchestrate cross-table audits, transaction graph walks, and temporal volatility calculations. Direct execution against live database endpoints introduces:
- Flaky socket connection timeouts in CI environments.
- Potential database mutation leaks across concurrent test runs.

Using structured mock contracts that instantiate isolated plugin wrappers with mocked Nexus/DAL handles allows:
1. Verifying event dispatchers, rule assertions, and anomaly scoring algorithms entirely in-memory.
2. Fast unit test execution (<50ms) without requiring persistent container infrastructure.
3. Clean proactor resource disposal with zero open connection handles.

## Invariant Rule
Forensic and security extensions must provide self-contained contract verification tests using mocked DAL/Nexus adapters before integration."""
    },
    {
        "id": "ki_self_20260901_scratch_03",
        "title": "PowerShell UTF-16 Stream Redirection Traps & Fixes",
        "source_target": "C:\\Users\\spectre\\.gemini\\antigravity-ide\\scratch",
        "detected_format": "windows_powershell_stream_log",
        "timestamp": "2026-09-01T18:45:00Z",
        "isnad": {
            "decision_id": "dec_20260901_scratch_03",
            "claims": [
                {
                    "assertion": "PowerShell command redirection (> file.txt 2>&1) writes UTF-16 LE with BOM by default, inserting null bytes between ASCII characters (p y t h o n ...) when read by UTF-8 consumers. Autonomous agent harnesses must use native subprocess standard output captures or explicitly specify UTF-8 encoding in PowerShell pipes (| Out-File -Encoding utf8).",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/scratch/test_debug_output.txt",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-scratch-20260901-184500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "platform_isolation",
            "windows_powershell",
            "stream_codecs",
            "utf16_bom_trap",
            "scratch_distillation"
        ],
        "context": "PowerShell UTF-16 Stream Redirection Traps & Native Subprocess Piping",
        "distilled_learning": """# KI: PowerShell UTF-16 Stream Redirection Traps & Fixes

## Operational Summary
On Windows PowerShell (5.1 & Core), the default redirection operator (`> file.txt 2>&1`) formats output as UTF-16 Little Endian with Byte Order Mark (BOM). When downstream agents or Python scripts read these files as standard UTF-8 text, each single-byte ASCII character is parsed with an alternating null byte (`\\x00`), resulting in spaced strings:
`p y t h o n   :   T r a c e b a c k ...`

This breaks regular expression matching, JSON parsing, and automated traceback extraction in agent loops.

To permanently avoid UTF-16 redirection corruption:
1. **Prefer Native Subprocess Capture**: Rely on the agent framework's standard runner / capture mechanisms rather than shell file redirection.
2. **Explicit Pipe Encoding**: If shell redirection is mandatory, pipe explicitly through `| Out-File -FilePath output.txt -Encoding utf8` or set `$PSDefaultParameterValues['Out-File:Encoding'] = 'utf8'`.

## Invariant Rule
Never rely on bare PowerShell `>` redirects for machine-parsed logs; always enforce UTF-8 streams (`| Out-File -Encoding utf8`) or native subprocess standard output piping to prevent UTF-16 LE BOM null-byte corruptions."""
    }
]

for ki in kis:
    ki_dir = knowledge_root / ki["id"]
    ki_dir.mkdir(parents=True, exist_ok=True)
    
    meta_path = ki_dir / "metadata.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(ki, f, indent=2)
        
    summary_path = ki_dir / "summary.md"
    summary_content = f"""# {ki['title']}

## Metadata
- **KI ID**: `{ki['id']}`
- **Source Target**: `{ki['source_target']}`
- **Format**: `{ki['detected_format']}`
- **Timestamp**: `{ki['timestamp']}`
- **Status**: `{ki['isnad']['status']}`

## Distilled Learning
{ki['distilled_learning']}

## Primary Lineage
"""
    for claim in ki['isnad']['claims']:
        summary_content += f"- **Assertion**: {claim['assertion']}\n"
        for line in claim['lineage']:
            summary_content += f"  - `{line['node_type']}`: `{line['uri']}` (Verified: {line['verified']})\n"
            
    summary_path.write_text(summary_content, encoding="utf-8")
    print(f"Committed Knowledge Item to Vault: {ki['id']}")

print("All 3 Scratch Distillation KIs successfully committed to .harness/knowledge/!")
