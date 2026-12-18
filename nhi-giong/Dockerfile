FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Mo hinh nhan dien nguoi noi CAM++ (3D-Speaker), ~28 MB
ADD https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx /app/models/
COPY app.py ui.html ./
ENV PYTHONUNBUFFERED=1
CMD ["python", "app.py"]
