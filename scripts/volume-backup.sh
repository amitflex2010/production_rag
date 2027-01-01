#!/bin/sh
# Runs inside the "backup" service, which sees the database, both data volumes and /backup.
set -eu
documents=/data/documents
keycloak=/data/keycloak

superuser() {
  PGPASSWORD="$SUPERUSER_PASSWORD" psql -h postgres -U "$SUPERUSER" -d "$DB_NAME" -XAtq \
    -v ON_ERROR_STOP=1 "$@"
}
refuse() { echo "Refused: $1" >&2; exit 1; }

case "$1" in
  dump)
    # The role that bypasses row-level security, so every tenant's rows are included.
    PGPASSWORD="$ADMIN_PASSWORD" pg_dump -h postgres -U helpdesk_admin -d "$DB_NAME" -Fc \
      -f /backup/database.dump
    tar -C "$documents" --numeric-owner -cf /backup/documents.tar .
    tar -C "$keycloak" --numeric-owner -cf /backup/keycloak.tar .
    {
      echo "database revision: $(superuser -c 'SELECT version_num FROM alembic_version')"
      echo "code commit: ${GIT_COMMIT:-unknown}"
    } > /backup/info.txt
    cd /backup && sha256sum database.dump documents.tar keycloak.tar info.txt > SHA256SUMS
    ;;
  check)
    (cd /backup && sha256sum --check --quiet SHA256SUMS) || refuse "the backup is damaged."
    tables=$(superuser -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
    [ "$tables" = 0 ] || refuse "the database already holds data."
    for folder in "$documents" "$keycloak"; do
      [ -z "$(find "$folder" -mindepth 1 -print -quit)" ] || refuse "$folder already holds files."
    done
    ;;
  load)
    PGPASSWORD="$SUPERUSER_PASSWORD" pg_restore -h postgres -U "$SUPERUSER" -d "$DB_NAME" \
      --exit-on-error --single-transaction /backup/database.dump
    # As root, tar keeps each file's owner, so the API and Keycloak can still write.
    tar -C "$documents" --numeric-owner -xpf /backup/documents.tar
    tar -C "$keycloak" --numeric-owner -xpf /backup/keycloak.tar
    ;;
  fingerprint)
    # What must be the same after a restore: rows, access rules and files.
    for table in $(superuser -c "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"); do
      superuser -c "SELECT 'table $table ' || count(*) || ' ' ||
        coalesce(md5(string_agg(md5(t::text), '' ORDER BY md5(t::text))), '-') FROM $table t"
    done
    superuser -c "SELECT 'rls', relname, relrowsecurity, relforcerowsecurity, relowner::regrole
      FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' ORDER BY relname"
    superuser -c "SELECT 'policy', tablename, policyname, cmd, roles, qual, with_check
      FROM pg_policies WHERE schemaname = 'public' ORDER BY tablename, policyname"
    superuser -c "SELECT 'grant', grantee, table_name, privilege_type
      FROM information_schema.role_table_grants WHERE table_schema = 'public' ORDER BY 2, 3, 4"
    superuser -c "SELECT 'function', proname, proowner::regrole, prosecdef, proacl
      FROM pg_proc WHERE pronamespace = 'public'::regnamespace AND prokind = 'f'
      AND NOT EXISTS (SELECT 1 FROM pg_depend WHERE objid = pg_proc.oid AND deptype = 'e')
      ORDER BY proname"
    (cd "$documents" && find . -type f -exec sha256sum {} + | sort -k 2)
    ;;
  *) refuse "unknown step $1" ;;
esac
