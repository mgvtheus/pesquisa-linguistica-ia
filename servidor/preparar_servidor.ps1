# Baixa o servidor Minecraft oficial e deixa tudo configurado para o experimento.
# Uso: clique com o botão direito > "Executar com o PowerShell", ou rode pelo instalar.bat
$ErrorActionPreference = "Stop"
$Versao = "1.21.11"
$Pasta = $PSScriptRoot
Set-Location $Pasta

# 1. Java 21+
$j = (cmd /c "java -version 2>&1" | Out-String)
if ($j -notmatch 'version "(2[1-9]|[3-9]\d)') {
  Write-Host "Java 21 ou mais novo não encontrado. Instale em https://adoptium.net (Temurin 21) e rode de novo." -ForegroundColor Red
  exit 1
}

# 2. Servidor oficial da Mojang (o mesmo usado nos testes)
if (-not (Test-Path "$Pasta\server.jar")) {
  Write-Host "Baixando o servidor oficial do Minecraft $Versao..."
  $man = Invoke-RestMethod "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
  $v = $man.versions | Where-Object { $_.id -eq $Versao } | Select-Object -First 1
  $info = Invoke-RestMethod $v.url
  Invoke-WebRequest $info.downloads.server.url -OutFile "$Pasta\server.jar"
}

# 3. EULA e configuração
"eula=true" | Out-File -Encoding ascii "$Pasta\eula.txt"
if (-not (Test-Path "$Pasta\server.properties")) {
  $senha = -join ((48..57) + (97..122) | Get-Random -Count 16 | ForEach-Object { [char]$_ })
  @"
motd=Pesquisa linguistica com IA
online-mode=false
enforce-secure-profile=false
server-ip=127.0.0.1
server-port=25565
enable-rcon=true
rcon.port=25575
rcon.password=$senha
spawn-protection=0
difficulty=easy
max-players=40
view-distance=8
simulation-distance=6
level-name=mundo
"@ | Out-File -Encoding ascii "$Pasta\server.properties"
  # coloca a mesma senha no config.yaml
  $cfg = Join-Path (Split-Path $Pasta) "config.yaml"
  (Get-Content $cfg -Encoding UTF8) -replace 'rcon_senha: ".*?"', "rcon_senha: `"$senha`"" | Set-Content $cfg -Encoding UTF8
  Write-Host "Senha RCON gerada e copiada para config.yaml."
}
Write-Host "Servidor pronto. Use iniciar_servidor.bat" -ForegroundColor Green
