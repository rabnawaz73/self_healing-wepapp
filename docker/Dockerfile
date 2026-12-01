FROM public.ecr.aws/lambda/python:3.12

RUN dnf update -y rpm --releasever 2023.12.20261112 \
    && dnf clean all

WORKDIR /var/task

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

ENV APP_VERSION=1.0
ENV ENVIRONMENT=production
ENV FORCE_UNHEALTHY=false

CMD ["app.main.handler"]
