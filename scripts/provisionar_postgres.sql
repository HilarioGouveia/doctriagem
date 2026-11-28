\getenv dono_configurado DOCTRIAGEM_DB_OWNER

DO $$
BEGIN
    IF current_setting('server_version_num')::integer < 170000 THEN
        RAISE EXCEPTION 'DocTriagem requer PostgreSQL 17 ou superior.';
    END IF;
END;
$$;

-- Serializa provisionamentos concorrentes na mesma base de manutenção.
SELECT pg_advisory_lock(hashtext('doctriagem:provisionar-banco'));

SELECT format(
    'CREATE DATABASE %I OWNER %I',
    'doctriagem',
    coalesce(nullif(:'dono_configurado', ''), current_user)
)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'doctriagem')
\gexec

\echo Banco doctriagem disponível. Bancos existentes não foram alterados.
