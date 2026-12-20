# Deployment

Use a new MySQL database for the vendor portal. The application does not migrate
or delete the old invoice database.

1. Install the dependencies from `requirements.txt` in the application environment.
2. Configure the application environment, including `DATABASE_URL`,
   `PUBLIC_BASE_URL` and a persistent `STORAGE_DIR`.
3. Run `flask --app wsgi init-db` against the new database (or import `deploy/schema.sql` in MySQL/MariaDB).
4. Run `flask --app wsgi create-superadmin` to create the first administrator.
5. Start the web application using the WSGI entry point `wsgi:app`.

The storage directory contains uploaded documents and portal branding. Keep it
persistent across deployments and available to every application instance.
