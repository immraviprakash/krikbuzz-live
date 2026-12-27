-- First boot only. Alembic and the app own one database without cluster privileges.
\getenv app_password KRIK_DB_PASSWORD
CREATE ROLE krik LOGIN PASSWORD :'app_password';
ALTER DATABASE krik OWNER TO krik;
