param(
    [Parameter(Mandatory=$true)][guid]$SubscriptionId,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9]{3,24}$')][string]$StorageName,
    [string]$ResourceGroup = "rg-aegislake-student",
    [switch]$CheckJob
)
$ErrorActionPreference = "Stop"

function Get-AzJson {
    param([Parameter(ValueFromRemainingArguments=$true)][string[]]$CommandArguments)
    $result = & az @CommandArguments
    if ($LASTEXITCODE -ne 0) { throw "Azure read failed. Check login, scope, RBAC and network policy." }
    return ($result | ConvertFrom-Json)
}

$account = Get-AzJson account show --subscription $SubscriptionId --output json
if ($account.state -ne "Enabled" -or $account.id -ne $SubscriptionId) {
    throw "The intended subscription is not enabled."
}
$offerUrl = "https://management.azure.com/subscriptions/${SubscriptionId}?api-version=2022-12-01"
$offer = Get-AzJson rest --method get --url $offerUrl --output json
if ($offer.subscriptionPolicies.quotaId -notmatch "(?i)student") {
    throw "Student offer not confirmed; this script does not change subscription offers."
}
$storage = Get-AzJson storage account show --subscription $SubscriptionId --resource-group $ResourceGroup --name $StorageName --output json
if ($storage.allowBlobPublicAccess -isnot [bool] -or $storage.allowBlobPublicAccess -or
    $storage.allowSharedKeyAccess -isnot [bool] -or $storage.allowSharedKeyAccess) {
    throw "Anonymous Blob access and Shared Key access must both be disabled."
}
if ($storage.minimumTlsVersion -ne "TLS1_2" -or $storage.enableHttpsTrafficOnly -isnot [bool] -or !$storage.enableHttpsTrafficOnly) {
    throw "Expected HTTPS-only storage with TLS 1.2 minimum."
}
$container = Get-AzJson storage container show --subscription $SubscriptionId --account-name $StorageName --name reports --auth-mode login --output json
if ($null -eq $container.properties) { throw "Container properties could not be verified." }
$access = [string]$container.properties.publicAccess
if ($access -and $access -notin @("None", "off")) {
    throw "The reports container must be private."
}
$blobs = @(Get-AzJson storage blob list --subscription $SubscriptionId --num-results "*" --account-name $StorageName --container-name reports --auth-mode login --output json)
$markers = @($blobs | Where-Object { $_.name -cmatch '^[0-9a-f]{20}/publication\.json$' })
if ($markers.Count -eq 0) { throw "No publication marker found for a synthetic run." }

$jobVerified = $null
if ($CheckJob) {
    $executions = @(Get-AzJson containerapp job execution list --subscription $SubscriptionId --resource-group $ResourceGroup --name aegislake-demo --output json)
    $successful = @($executions | Where-Object { $_.properties.status -eq "Succeeded" })
    if ($successful.Count -eq 0) { throw "No successful job execution was observed." }
    $jobVerified = $true
}
[pscustomobject]@{
    studentOfferConfirmed = $true
    storageHttpsOnly = $true
    sharedKeyDisabled = $true
    publicBlobAccessDisabled = $true
    privateContainerRead = $true
    reportContentVerified = $false
    publicationMarkers = $markers.Count
    optionalJobSucceeded = $jobVerified
    creditBalanceVerified = $false
    note = "Read-only configuration checks. Confirm remaining student credit separately in the portal."
} | ConvertTo-Json
