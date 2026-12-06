FROM apache/airflow:2.10.5-python3.11
USER root
# pg_dump harus versi 16 (sama dengan server). Debian bawaan hanya punya 15 -> pakai repo resmi PGDG.
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
 && install -d /usr/share/postgresql-common/pgdg \
 && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
 && . /etc/os-release \
 && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
 && rm -rf /var/lib/apt/lists/*
 
USER airflow
COPY requirements-airflow.txt /tmp/requirements-airflow.txt
RUN pip install --no-cache-dir "apache-airflow==2.10.5" -r /tmp/requirements-airflow.txt
ENV PATH="/usr/lib/postgresql/16/bin:${PATH}"
ENV STREAMLIT_THEME_BASE=light \
    STREAMLIT_THEME_PRIMARY_COLOR=#F26B5B \
    STREAMLIT_THEME_BACKGROUND_COLOR=#FFFFFF \
    STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR=#F6F5FC \
    STREAMLIT_THEME_TEXT_COLOR=#16124F \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false