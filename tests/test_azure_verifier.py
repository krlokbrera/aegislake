"""Run the storage verifier against offline CLI responses on hosts with PowerShell 7."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not PWSH, reason="PowerShell 7 required")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-azure.ps1"
MOCK = r"""
$ErrorActionPreference = 'Stop'
function az {
    $global:LASTEXITCODE = 0
    $cmd = $args -join ' '
    if ($cmd -like 'storage *' -and $cmd -notlike '*--subscription 11111111-2222-3333-4444-555555555555 *') {
        throw 'missing scope'
    }
    switch -wildcard ($cmd) {
        'account show *' { '{"state":"Enabled","id":"11111111-2222-3333-4444-555555555555"}' }
        'rest --method get *' { '{"subscriptionPolicies":{"quotaId":"AzureStudents_2018"}}' }
        'storage account show *' { '{"allowBlobPublicAccess":false,"allowSharedKeyAccess":false,"minimumTlsVersion":"TLS1_2","enableHttpsTrafficOnly":true}' }
        'storage container show *--auth-mode login *' { '{"properties":{"publicAccess":null}}' }
        'storage blob list *--auth-mode login *' { '[{"name":"1234567890abcdef1234/publication.json"}]' }
        'containerapp job execution list *' { '[{"properties":{"status":"Succeeded"}}]' }
        default { throw 'unexpected Azure command' }
    }
}
& $env:VERIFIER -SubscriptionId '11111111-2222-3333-4444-555555555555' -StorageName 'example123' -CheckJob
"""


def run_mock(tmp_path, source):
    import os

    path = tmp_path / "offline.ps1"
    path.write_text(source)
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(path)],
        capture_output=True,
        text=True,
        timeout=20,
        env={**os.environ, "VERIFIER": str(SCRIPT)},
    )


def test_marker_is_not_a_verified_report(tmp_path):
    result = run_mock(tmp_path, MOCK)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["publicationMarkers"] == 1
    assert data["reportContentVerified"] is False
    assert data["creditBalanceVerified"] is False
    assert data["optionalJobSucceeded"] is True


@pytest.mark.parametrize(
    ("original", "replacement", "reason"),
    [
        ("Enabled", "Disabled", "not enabled"),
        ("AzureStudents_2018", "Enterprise", "Student offer"),
        ('"allowSharedKeyAccess":false', '"allowSharedKeyAccess":true', "Shared Key"),
        ('"allowBlobPublicAccess":false', '"allowBlobPublicAccess":null', "Shared Key"),
        ("TLS1_2", "TLS1_0", "HTTPS-only"),
        ('"publicAccess":null', '"publicAccess":"blob"', "must be private"),
        ("1234567890abcdef1234/", "unrelated/", "No publication marker"),
        ("Succeeded", "Failed", "No successful job"),
        ("$global:LASTEXITCODE = 0", "$global:LASTEXITCODE = 1", "Azure read failed"),
    ],
)
def test_invalid_or_incomplete_deployment(tmp_path, original, replacement, reason):
    result = run_mock(tmp_path, MOCK.replace(original, replacement))
    assert result.returncode != 0
    assert reason in result.stderr
