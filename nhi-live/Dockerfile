FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libopus0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY nhi_live.py test_robot.py tuya_switch.py ./
ENV PYTHONUNBUFFERED=1 PYTHONWARNINGS=ignore TZ=Asia/Ho_Chi_Minh
CMD ["python", "nhi_live.py"]
