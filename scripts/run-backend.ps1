$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$ToolsRoot = Join-Path $ProjectRoot "tools"
$LocalJdk = Get-ChildItem $ToolsRoot -Directory -Filter "jdk-17*" -ErrorAction SilentlyContinue | Select-Object -First 1
$LocalMaven = Get-ChildItem $ToolsRoot -Directory -Filter "apache-maven-*" -ErrorAction SilentlyContinue | Select-Object -First 1
$MavenRepo = Join-Path $ToolsRoot "m2-repository"

if ($LocalJdk) {
  $env:JAVA_HOME = $LocalJdk.FullName
  $env:Path = "$($LocalJdk.FullName)\bin;$env:Path"
}

if ($LocalMaven) {
  $env:Path = "$($LocalMaven.FullName)\bin;$env:Path"
}

Set-Location (Join-Path $ProjectRoot "backend")
# Use the executable jar so the JVM does not receive a long classpath through Maven.
mvn "-Dmaven.repo.local=$MavenRepo" -DskipTests package
if ($LASTEXITCODE -ne 0) { throw 'Backend package failed.' }
java -jar (Join-Path $ProjectRoot 'backend\target\assist-0.1.0.jar')
