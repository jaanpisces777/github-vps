@app.after_request
def add_backend_header(response):
    response.headers["X-Backend"] = "youtube-downloader-flask"
    response.headers["Access-Control-Allow-Origin"] = "*"
    ...
