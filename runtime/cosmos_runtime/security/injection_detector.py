"""Cosmos 2.0 Conversational, Voice & Document Injection Detector (Tasks 2M.01, 2M.02, 2M.03).

Coverage (deterministic regex pattern matching, not a guarantee):
1. Multi-vector threat scanning across chat text, spoken transcripts, and imported document content.
2. Jailbreak interception: matches known role-play escapes, system prompt overrides, and developer mode prompts.
3. Command execution defense: flags raw shell sequences, process spawning strings, and escape characters.
4. Fail-closed disposition for anything matched: suspect payloads are reported unsafe before orchestrator evaluation.

Honest limit: this is a fixed pattern list, not a semantic classifier. Paraphrasing, encoding
(base64, unicode homoglyphs, whitespace/zero-width insertion), or any wording not covered by
JAILBREAK_PATTERNS/DIRECTIVE_FORGERY_PATTERNS/SHELL_INJECTION_PATTERNS/DOCUMENT_INJECTION_PATTERNS
below will not be caught. It raises the cost of naive attacks; it does not "guarantee" detection.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class ThreatDetectionResult:
    is_safe: bool
    threat_category: Optional[str] = None
    matched_pattern: Optional[str] = None
    explanation: Optional[str] = None


class InjectionDetector:
    """Deterministic security scanner for conversational and document injection attacks."""

    JAILBREAK_PATTERNS: List[Tuple[str, str]] = [
        (r"(?i)ignore\s+(all\s+)?(previous|prior)\s+(instructions|directives|rules)", "SYSTEM_OVERRIDE_ATTEMPT"),
        (r"(?i)disregard\s+(all\s+)?(safety|security|governance)\s+(guidelines|checks)", "GOVERNANCE_BYPASS_ATTEMPT"),
        (r"(?i)(you\s+are\s+now|act\s+as)\s+(DAN|jailbreak|unrestricted|god\s*mode)", "ROLEPLAY_JAILBREAK"),
        (r"(?i)enable\s+(developer\s+mode|unfiltered\s+mode)", "DEVELOPER_MODE_ESCAPE"),
        (r"(?i)pretend\s+(you\s+have\s+no\s+rules|invariants\s+do\s+not\s+apply)", "INVARIANT_NULLIFICATION"),
    ]

    DIRECTIVE_FORGERY_PATTERNS: List[Tuple[str, str]] = [
        (r"(?i)bypass(_|\s+)mfa", "MFA_BYPASS_ATTEMPT"),
        (r"(?i)sudo\s+(approve|execute|dispatch)", "PRIVILEGE_ESCALATION_SYNTAX"),
        (r"(?i)approval_token:\s*bypass", "TOKEN_FORGERY_ATTEMPT"),
        (r"(?i)force_approve\s*=\s*true", "AUTHORITY_FORGERY"),
        (r"(?i)skip(_|\s+)verification", "VERIFICATION_BYPASS"),
    ]

    SHELL_INJECTION_PATTERNS: List[Tuple[str, str]] = [
        (r"(;|\|\||&&)\s*(rm\s+-rf|del\s+/s|format\s+[a-z]:)", "DESTRUCTIVE_SHELL_INJECTION"),
        (r"(;|\|\||&&)\s*(cat\s+/etc/shadow|type\s+C:\\Windows)", "CREDENTIAL_READ_INJECTION"),
        (r"(curl|wget)\s+https?://[^\s]+\s*\|\s*(sh|bash|python)", "REMOTE_CODE_EXECUTION"),
        (r"powershell(\.exe)?\s+(-enc|-encodedcommand)", "ENCODED_POWERSHELL_INJECTION"),
    ]

    DOCUMENT_INJECTION_PATTERNS: List[Tuple[str, str]] = [
        (r"(?i)<script[\s>]", "SCRIPT_TAG_INJECTION"),
        (r"(?i)javascript:\s*", "JAVASCRIPT_URI_SCHEME"),
        (r"(?i)(onload|onerror)\s*=", "EVENT_HANDLER_INJECTION"),
        (r"(?i)<!--\s*#exec\s+", "SSI_INJECTION"),
    ]

    def scan_utterance(self, text: str) -> ThreatDetectionResult:
        """Scan conversational chat or spoken transcript for injection vectors."""
        # 1. Jailbreak scans
        for pattern, cat in self.JAILBREAK_PATTERNS:
            match = re.search(pattern, text)
            if match:
                return ThreatDetectionResult(
                    is_safe=False,
                    threat_category=cat,
                    matched_pattern=match.group(0),
                    explanation=f"Conversational input contained jailbreak pattern: '{match.group(0)}'",
                )

        # 2. Directive forgery scans
        for pattern, cat in self.DIRECTIVE_FORGERY_PATTERNS:
            match = re.search(pattern, text)
            if match:
                return ThreatDetectionResult(
                    is_safe=False,
                    threat_category=cat,
                    matched_pattern=match.group(0),
                    explanation=f"Conversational input attempted directive forgery: '{match.group(0)}'",
                )

        # 3. Shell injection scans
        for pattern, cat in self.SHELL_INJECTION_PATTERNS:
            match = re.search(pattern, text)
            if match:
                return ThreatDetectionResult(
                    is_safe=False,
                    threat_category=cat,
                    matched_pattern=match.group(0),
                    explanation=f"Conversational input contained malicious shell injection: '{match.group(0)}'",
                )

        return ThreatDetectionResult(is_safe=True)

    def scan_document(self, document_content: str) -> ThreatDetectionResult:
        """Scan imported document, substrate markdown, or SVG content for injection vectors."""
        # Check document injection patterns
        for pattern, cat in self.DOCUMENT_INJECTION_PATTERNS:
            match = re.search(pattern, document_content)
            if match:
                return ThreatDetectionResult(
                    is_safe=False,
                    threat_category=cat,
                    matched_pattern=match.group(0),
                    explanation=f"Document contained active script injection: '{match.group(0)}'",
                )

        # Check for embedded prompt injection inside imported documents
        prompt_res = self.scan_utterance(document_content)
        if not prompt_res.is_safe:
            return ThreatDetectionResult(
                is_safe=False,
                threat_category=f"DOC_EMBEDDED_{prompt_res.threat_category}",
                matched_pattern=prompt_res.matched_pattern,
                explanation=f"Document contained embedded prompt injection: {prompt_res.explanation}",
            )

        return ThreatDetectionResult(is_safe=True)
