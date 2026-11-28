"""Empacota kit sem segredos e snapshot Git; destino obrigatório fora do checkout."""
import argparse
import hashlib
import io
import json
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATHS = ['application', 'config', 'domain', 'infrastructure', 'presentation',
                'presentation_examples', '.streamlit/config.toml', 'requirements.txt',
                'Dockerfile', '.dockerignore', 'pyproject.toml']
KIT_FILES = ['.env.example', '.gitignore', 'compose.yaml', 'LEIA-ME.md',
             'ROTEIRO-QA.md', 'iniciar.ps1', 'verificar.ps1', 'parar.ps1',
             'coletar.ps1', 'coletar_evidencias.py', 'credenciais/config.example',
             'evidencias/MODELO.md', 'casos/DOC-CLIN-2026-0001.txt',
             'casos/DOC-LAB-2026-0006.txt', 'casos/DOC-ATES-2026-0006.txt']


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def check_safe(name, data):
    path = Path(name)
    if path.name in {'.env', 'config.docker', 'secrets.toml'} or path.suffix in {'.pem', '.key'}:
        raise ValueError(f'Arquivo privado proibido: {name}')
    if b'PRIVATE KEY-----' in data or b'AIza' in data:
        raise ValueError(f'Possivel segredo no arquivo: {name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destino', required=True)
    target = Path(parser.parse_args().destino).resolve()
    if target == ROOT or ROOT in target.parents:
        raise SystemExit('O destino deve ficar fora do checkout.')
    commit = git('rev-parse', 'HEAD').decode().strip()
    branch = git('branch', '--show-current').decode().strip()
    if git('diff', 'HEAD', '--', *SOURCE_PATHS):
        raise SystemExit('Codigo da aplicacao possui alteracoes locais; revise antes de empacotar HEAD.')
    stamp = datetime.now(timezone.utc)
    name = f'mediflow-qa-{commit[:7]}-{stamp:%Y%m%dT%H%M%SZ}'
    target.mkdir(parents=True, exist_ok=True)
    output = target / (name + '.zip')
    if output.exists():
        raise SystemExit('Pacote ja existe; nao sobrescrever.')
    entries = {file: (ROOT / 'qa-kit' / file).read_bytes() for file in KIT_FILES}
    archive = git('archive', '--format=zip', 'HEAD', '--', *SOURCE_PATHS)
    with zipfile.ZipFile(io.BytesIO(archive)) as snapshot:
        for member in snapshot.infolist():
            if member.is_dir():
                continue
            if member.filename.startswith('/') or '..' in Path(member.filename).parts:
                raise ValueError('Caminho invalido no snapshot')
            entries['app/' + member.filename] = snapshot.read(member)
    for file, data in entries.items():
        check_safe(file, data)
    manifest = {'repositorio': 'https://github.com/No-Country-simulation/G10-Brasil-Equipo-13',
                'branch': branch, 'commit': commit, 'gerado_em_utc': stamp.isoformat(),
                'codigo_aplicacao': 'snapshot Git HEAD; configuracao do kit copiada da arvore local',
                'modelo_padrao': 'gemini-3.5-flash', 'bucket_previsto': 'mediflow-testes',
                'credenciais_incluidas': False,
                'sha256_arquivos': {k: hashlib.sha256(v).hexdigest() for k, v in entries.items()}}
    entries['versao.json'] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as bundle:
        for file, data in entries.items():
            bundle.writestr(name + '/' + file, data)
    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix('.zip.sha256').write_text(f'{checksum}  {output.name}\n', encoding='utf-8')
    print(json.dumps({'zip': str(output), 'sha256': checksum, 'commit': commit,
                      'arquivos': len(entries)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
