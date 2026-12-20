import multiprocessing

bind = "127.0.0.1:8000"
workers = min(4, multiprocessing.cpu_count() * 2 + 1)
timeout = 60
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
