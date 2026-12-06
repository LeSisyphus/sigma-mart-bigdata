FROM python:3.11-slim
WORKDIR /app
COPY requirements-dashboard.txt .
RUN pip install --no-cache-dir -r requirements-dashboard.txt
COPY app.py .
EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--browser.gatherUsageStats=false"]
ENV STREAMLIT_THEME_BASE=light \
    STREAMLIT_THEME_PRIMARY_COLOR=#F26B5B \
    STREAMLIT_THEME_BACKGROUND_COLOR=#FFFFFF \
    STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR=#F6F5FC \
    STREAMLIT_THEME_TEXT_COLOR=#16124F \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false