import modal

app = modal.App("test")

@app.function()
def hello():
    return "Modal is working"

@app.local_entrypoint()
def main():
    print(hello.remote())