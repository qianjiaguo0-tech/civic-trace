# Run from repository root.
param([string] $Python="python",[int] $Port=8756,[switch] $IndexOnly,[switch] $FetchPdf)
$ErrorActionPreference = "Stop"
if (!(Test-Path -LiteralPath ".env")) {
    & $Python -c "import secrets; open('.env','x',encoding='ascii').write('CIVIC_DB_PASSWORD='+secrets.token_hex(24)+'\n')"
    if($LASTEXITCODE){throw "Could not create project credential"}
}
docker compose up -d --wait db
if($LASTEXITCODE){throw "PostgreSQL did not start"}
if($FetchPdf){
    & $Python -m civic.sh_import --all
    if($LASTEXITCODE){throw "PDF signature or download failed. Review the source before importing."}
}
$env:CIVIC_SH_PROFILE="pg-bge"
& $Python -m civic.sh_kb
if($LASTEXITCODE){throw "Index validation failed"}
if(!$IndexOnly){
    & $Python -m uvicorn civic.api:app --host 127.0.0.1 --port $Port
}
