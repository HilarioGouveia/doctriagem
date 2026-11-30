BEGIN;

DO $$
BEGIN
    IF current_database() <> 'doctriagem' THEN
        RAISE EXCEPTION 'A migração só pode ser aplicada ao banco doctriagem.';
    END IF;
    IF current_setting('server_version_num')::integer < 170000 THEN
        RAISE EXCEPTION 'DocTriagem requer PostgreSQL 17 ou superior.';
    END IF;
END;
$$;

SELECT pg_advisory_xact_lock(hashtext('doctriagem:migracoes'));

CREATE SCHEMA IF NOT EXISTS doctriagem;
CREATE TABLE IF NOT EXISTS doctriagem.migracoes (
    versao integer PRIMARY KEY,
    aplicada_em timestamptz NOT NULL DEFAULT now()
);

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 1
) AS aplicar_001
\gset

\if :aplicar_001
\ir migrations/001_lotes_documentos_execucoes.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (1);
\endif

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 2
) AS aplicar_002
\gset

\if :aplicar_002
\ir migrations/002_fila_revisao.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (2);
\endif

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 3
) AS aplicar_003
\gset

\if :aplicar_003
\ir migrations/003_fila_urgencias.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (3);
\endif

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 4
) AS aplicar_004
\gset

\if :aplicar_004
\ir migrations/004_reprocessamento.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (4);
\endif

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 5
) AS aplicar_005
\gset

\if :aplicar_005
\ir migrations/005_catalogo_documentos.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (5);
\endif

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 6
) AS aplicar_006
\gset

\if :aplicar_006
\ir migrations/006_canal_origem.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (6);
\endif

SELECT NOT EXISTS (
    SELECT 1 FROM doctriagem.migracoes WHERE versao = 7
) AS aplicar_007
\gset

\if :aplicar_007
\ir migrations/007_tempos_triagem.sql
INSERT INTO doctriagem.migracoes (versao) VALUES (7);
\endif

COMMIT;
