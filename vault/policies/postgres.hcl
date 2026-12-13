# PostgreSQL StatefulSet: its superuser password (POSTGRES_PASSWORD_FILE).
path "secret/data/settlesafe/pg-superuser" {
  capabilities = ["read"]
}
