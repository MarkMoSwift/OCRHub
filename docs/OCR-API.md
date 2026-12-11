# OCR API v1

Use the deployment URL as `BASE`, without the trailing slash. For example, `https://ocr.example.com` or `https://example.com/tools/ocr`. All examples use synthetic files.

Sign in to OCRHub and open **API Keys**. Choose a name, an expiration of 1–365 days and **Submit jobs** and/or **Read results**. Copy the full key when it is displayed. The list shows the prefix, scopes, expiration, last use and status. To rotate a key, create and test the replacement in your client, then revoke the old key from the same page. A backup restore invalidates all existing keys. Use HTTPS for remote requests.

| Method and path | Scope | Success |
| --- | --- | --- |
| `POST /api/v1/jobs` | `submit` | `202`, `Location` header and `{"id":"…"}` |
| `GET /api/v1/jobs/{id}` | `read` | `200` with status, file slots and names |
| `GET /api/v1/jobs/{id}/text/{slot}` | `read` | `200`, UTF-8 text, zero-based slot |
| `GET /api/v1/jobs/{id}/download` | `read` | `200`, ZIP containing text results |
| `GET /api/v1/jobs/{id}/searchable-pdf/{slot}` | `read` | `200`, PDF attachment if the job detail marks that slot `searchable_pdf: true` |

Send the key through `Authorization: Bearer …`. Upload one to five files in a multipart form using the `files` field. The existing upload and OCR limits apply. Poll the returned `Location` every two seconds while the state is `queued` or `running`. Download after `succeeded`. A `failed` job includes an `error` field. The Web history can show and delete the same account's jobs.

`401` means a key is missing, invalid, expired, revoked or disabled. `403` means it lacks the required scope. `404` covers an unavailable resource or result. `400`, `413`, and `415` indicate invalid input, excess upload size or unsupported content. `429` includes `Retry-After`. API submissions are limited to 30 accepted jobs per account in any rolling hour, three queued or running jobs per account, and the shared ten-job queue. Multiple keys share the account quota. Retrying a submission after losing the response can create a duplicate. Check Web history if the outcome is uncertain.

## cURL

Create a key in **API Keys**, then load it without putting it in shell history. This example uses Bash, cURL and `jq`.

```bash
BASE=https://ocr.example.com
read -r -s -p 'OCR API key: ' OCR_KEY; printf '\n'
ocr_curl() { curl --fail-with-body --silent --show-error --config - "$@" <<< "header = \"Authorization: Bearer $OCR_KEY\""; }
job=$(ocr_curl -F 'files=@sample.png' "$BASE/api/v1/jobs" | jq -er .id)
while :; do
  state=$(ocr_curl "$BASE/api/v1/jobs/$job" | jq -er .state) || break
  case "$state" in
    succeeded) ocr_curl -o results.zip "$BASE/api/v1/jobs/$job/download"; break ;;
    failed) ocr_curl "$BASE/api/v1/jobs/$job"; break ;;
    *) sleep 2 ;;
  esac
done
unset OCR_KEY
```

To revoke the key, select **Revoke** beside it in **API Keys**. A subsequent call with that key returns `401`.

## PowerShell 7

Create a key in **API Keys** with both scopes and paste it at the masked prompt.

```powershell
$base = 'https://ocr.example.com'
$key = Read-Host 'OCR API key' -MaskInput
try {
    $auth = @{ Authorization = "Bearer $key" }
    $job = Invoke-RestMethod "$base/api/v1/jobs" -Method Post -Headers $auth -Form @{ files = Get-Item ./sample.png }
    do {
        Start-Sleep -Seconds 2
        $status = Invoke-RestMethod "$base/api/v1/jobs/$($job.id)" -Headers $auth
    } while ($status.state -in 'queued', 'running')
    if ($status.state -ne 'succeeded') { throw $status.error }
    Invoke-WebRequest "$base/api/v1/jobs/$($job.id)/download" -Headers $auth -OutFile ./results.zip
} finally { Remove-Variable key, auth -ErrorAction SilentlyContinue }
```

Revoke it from **API Keys** after use if it was created only for this example.
