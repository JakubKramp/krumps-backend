from datetime import timedelta
from pathlib import Path

import boto3
from fastapi import HTTPException, UploadFile
from google.cloud.storage import Client


class FileUploader:
    def __init__(self, file: UploadFile):
        self.file = file
        self.validate_file()
        self.client = self.get_client()

    def validate_file(self):
        from config import settings

        if self.file.filename and self.file.filename.split(".")[-1] not in settings.ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Unsupported file format")
        if self.file.size and self.file.size > settings.FILE_MAX_UPLOAD_SIZE:
            raise HTTPException(status_code=400, detail="File too large")

    async def upload_file(self):
        raise NotImplementedError

    @staticmethod
    def get_client():
        raise NotImplementedError

    @staticmethod
    def delete_file(filename: str):
        raise NotImplementedError

    @staticmethod
    def get_url(filename: str) -> str:
        raise NotImplementedError

    @staticmethod
    def read_file(filename: str) -> bytes:
        """
        Fetch an object's bytes. Used when rendering PDFs: WeasyPrint needs the
        image itself, and going via get_url() would make rendering depend on an
        HTTP round-trip against a presigned URL that may already have expired.
        """
        raise NotImplementedError


class GcloudFileUploader(FileUploader):
    @staticmethod
    def get_client() -> Client:
        from config import settings

        return Client.from_service_account_json(settings.GCLOUD_KEY_FILE)

    async def upload_file(self):
        from config import settings

        self.validate_file()
        bucket = self.client.bucket(settings.GCLOUD_BUCKET_NAME)
        blob = bucket.blob(self.file.filename)
        contents = await self.file.read()
        blob.upload_from_string(contents, content_type=self.file.content_type)

    @staticmethod
    def delete_file(filename: str):
        from config import settings

        client = Client.from_service_account_json(settings.GCLOUD_KEY_FILE)
        bucket = client.bucket(settings.GCLOUD_BUCKET_NAME)
        blob = bucket.blob(filename)
        blob.delete()

    @staticmethod
    def get_url(filename: str) -> str:
        from config import settings

        client = Client.from_service_account_json(settings.GCLOUD_KEY_FILE)
        bucket = client.bucket(settings.GCLOUD_BUCKET_NAME)
        blob = bucket.blob(filename)
        return blob.generate_signed_url(
            expiration=timedelta(seconds=settings.FILE_URL_EXPIRATION_SECONDS), method="GET"
        )

    @staticmethod
    def read_file(filename: str) -> bytes:
        from config import settings

        client = Client.from_service_account_json(settings.GCLOUD_KEY_FILE)
        bucket = client.bucket(settings.GCLOUD_BUCKET_NAME)
        return bucket.blob(filename).download_as_bytes()


class S3FileUploader(FileUploader):
    @staticmethod
    def get_client():
        from config import settings

        return boto3.client("s3", region_name=settings.AWS_REGION)

    async def upload_file(self):
        from config import settings

        self.validate_file()
        print("Uploading file:")
        contents = await self.file.read()
        self.client.put_object(
            Bucket=settings.AWS_BUCKET_NAME,
            Key=self.file.filename,
            Body=contents,
            ContentType=self.file.content_type,
        )
        print("File uploaded successfully")

    @staticmethod
    def delete_file(filename: str):
        from config import settings

        client = boto3.client("s3", region_name=settings.AWS_REGION)
        client.delete_object(Bucket=settings.AWS_BUCKET_NAME, Key=filename)

    @staticmethod
    def get_url(filename: str) -> str:
        from config import settings

        client = boto3.client("s3", region_name=settings.AWS_REGION)
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.AWS_BUCKET_NAME, "Key": filename},
            ExpiresIn=settings.FILE_URL_EXPIRATION_SECONDS,
        )

    @staticmethod
    def read_file(filename: str) -> bytes:
        from config import settings

        client = boto3.client("s3", region_name=settings.AWS_REGION)
        return client.get_object(Bucket=settings.AWS_BUCKET_NAME, Key=filename)["Body"].read()


# Smallest valid baseline JPEG: 1x1 grayscale, 141 bytes. Lets tests exercise the
# real image path -- decoded by a renderer, not just passed around -- with no bucket.
BLANK_JPEG = bytes(
    [0xFF, 0xD8]                                                            # SOI
    + [0xFF, 0xDB, 0x00, 0x43, 0x00] + [0xFF] * 64                          # DQT
    + [0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x00, 0x01, 0x00, 0x01, 0x01, 0x01, 0x11, 0x00]  # SOF0
    + [0xFF, 0xC4, 0x00, 0x14, 0x00] + [0x01] + [0x00] * 15 + [0x00]        # DHT (DC)
    + [0xFF, 0xC4, 0x00, 0x14, 0x10] + [0x01] + [0x00] * 15 + [0x00]        # DHT (AC)
    + [0xFF, 0xDA, 0x00, 0x08, 0x01, 0x01, 0x00, 0x00, 0x3F, 0x00]          # SOS
    + [0x3F]                                                                # DC=0, EOB
    + [0xFF, 0xD9]                                                          # EOI
)


class TestFileUploader(FileUploader):
    # Not a test class -- the name only means "the uploader used in tests".
    # Without this pytest tries to collect it and warns about the constructor.
    __test__ = False

    @staticmethod
    async def get_client():
        return None

    async def upload_file(self):
        return "FakeUrl"

    @staticmethod
    def delete_file(filename: str):
        return "Deleted"

    @staticmethod
    def get_url(filename: str) -> str:
        return "FakeUrl"

    @staticmethod
    def read_file(filename: str) -> bytes:
        return BLANK_JPEG


class LocalFileUploader(FileUploader):
    @staticmethod
    def get_client():
        from config import settings

        media_dir = Path(settings.LOCAL_MEDIA_DIR)
        media_dir.mkdir(parents=True, exist_ok=True)
        return media_dir

    async def upload_file(self):
        self.validate_file()
        if not self.file.filename:
            raise HTTPException(status_code=400, detail="Filename is required")
        contents = await self.file.read()
        (self.client / self.file.filename).write_bytes(contents)

    @staticmethod
    def delete_file(filename: str):
        from config import settings

        path = Path(settings.LOCAL_MEDIA_DIR) / filename
        if path.exists():
            path.unlink()

    @staticmethod
    def get_url(filename: str) -> str:
        from config import settings

        return str((Path(settings.LOCAL_MEDIA_DIR) / filename).resolve())

    @staticmethod
    def read_file(filename: str) -> bytes:
        from config import settings

        return (Path(settings.LOCAL_MEDIA_DIR) / filename).read_bytes()


FILE_UPLOADER_CLASSES = {
    "local": LocalFileUploader,
    "google": GcloudFileUploader,
    "aws": S3FileUploader,
    "test": TestFileUploader,
}
