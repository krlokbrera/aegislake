# Verify an existing student storage deployment

This read-only check targets the optional report storage described in [AZURE.md](AZURE.md). The [Wazuh VM lab](AZURE_WAZUH_LAB_ES.md) has its own credit guard and service checks. Running the storage check cannot authorize a lab cycle.

From a signed-in Azure CLI session with read access to the intended subscription and Blob data, run the following in PowerShell 7 from the repository root.

```powershell
./scripts/verify-azure.ps1 -SubscriptionId $subscriptionId -StorageName $storageName
```

Set `-ResourceGroup` if the group differs from `rg-aegislake-student`. Use `-CheckJob` only for deployments that include the optional job. It checks for a successful execution in the returned history. A failure to read configuration or find a marker stops the script.

The result covers the subscription offer, account access settings, HTTPS, TLS, the reports container and the number of matching marker names. It never downloads report contents. A marker alone cannot establish that the reports are complete, readable or accurate.

Record live acceptance separately with the operator. Check available credit, region and quota, review the deployment plan and result, confirm anonymous access denial and read a report with an authorized identity. Record any job execution, costs and cleanup privately. Keep subscription identifiers, reports and access details out of Git.

To run the offline checks, use `python -m pytest -q tests/test_azure_verifier.py` with PowerShell 7 on PATH. The tests replace Azure CLI with in-memory responses and never contact Azure.
