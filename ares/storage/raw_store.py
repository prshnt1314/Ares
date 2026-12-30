"""Local raw JSON storage and optional Cloudflare R2 S3-compatible adapter."""
from pathlib import Path
import hashlib, json, os

class LocalRawStore:
    def __init__(self, root):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True)
    def put_json(self,key,payload):
        key=key.replace("..","_").lstrip("/"); path=self.root/key; path.parent.mkdir(parents=True,exist_ok=True)
        raw=json.dumps(payload,ensure_ascii=False,sort_keys=True,indent=2).encode("utf-8")
        path.write_bytes(raw)
        return {"uri":str(path.resolve()),"sha256":hashlib.sha256(raw).hexdigest()}

class R2RawStore:
    def __init__(self):
        try: import boto3
        except ImportError as e: raise RuntimeError("Install boto3 to use R2RawStore") from e
        account=os.getenv("R2_ACCOUNT_ID"); key=os.getenv("R2_ACCESS_KEY_ID")
        secret=os.getenv("R2_SECRET_ACCESS_KEY"); self.bucket=os.getenv("R2_BUCKET")
        if not all([account,key,secret,self.bucket]): raise ValueError("R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET are required")
        self.client=boto3.client("s3",endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
            aws_access_key_id=key,aws_secret_access_key=secret,region_name="auto")
    def put_json(self,key,payload):
        raw=json.dumps(payload,ensure_ascii=False,sort_keys=True,indent=2).encode("utf-8")
        digest=hashlib.sha256(raw).hexdigest()
        self.client.put_object(Bucket=self.bucket,Key=key,Body=raw,ContentType="application/json",Metadata={"sha256":digest})
        return {"uri":f"r2://{self.bucket}/{key}","sha256":digest}
