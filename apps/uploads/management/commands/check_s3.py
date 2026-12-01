"""`python manage.py check_s3`: is the Amazon S3 bucket in the .env alive, and what can its key do?

It only reads by default (who the key is, whether the bucket exists, a few object names, whether a picture opens without
signing in). `--write-test` also puts one tiny file and deletes it, to learn if the key may write. Keys are never
shown."""

import urllib.error
import urllib.request
import uuid

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

OK, BAD, INFO = "PASS", "FAIL", "INFO"


class Command(BaseCommand):
    help = "Checks the Amazon S3 bucket and keys set in the .env (read only unless --write-test is given)."

    def add_arguments(self, parser):
        parser.add_argument("--write-test", action="store_true", help="also upload one tiny file and delete it")

    def line(self, state: str, text: str) -> None:
        style = {OK: self.style.SUCCESS, BAD: self.style.ERROR}.get(state, self.style.WARNING)
        self.stdout.write(f"{style(f'[{state}]')} {text}")

    def handle(self, *args, **options):
        try:
            import boto3
            from botocore.exceptions import BotoCoreError, ClientError
        except ImportError:
            raise CommandError("boto3 is not installed. Run: pip install -r requirements/base.txt") from None

        missing = [
            n
            for n in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_BUCKET", "AWS_DEFAULT_REGION")
            if not getattr(settings, n)
        ]
        if missing:
            raise CommandError(f"Missing in the .env: {', '.join(missing)}")
        bucket, region = settings.AWS_BUCKET, settings.AWS_DEFAULT_REGION
        self.line(OK, f"The .env has the key, the secret, the bucket ({bucket}) and the region ({region}).")

        session = boto3.session.Session(
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=region,
        )
        s3 = session.client("s3")

        def code_of(error: Exception) -> str:
            return (
                error.response.get("Error", {}).get("Code", type(error).__name__)
                if hasattr(error, "response")
                else (type(error).__name__)
            )

        # 1. Is the key alive? (A switched-off or deleted key is refused here.)
        try:
            who = session.client("sts").get_caller_identity()
            self.line(OK, f"The key is active. It belongs to {who['Arn']} (account {who['Account']}).")
        except (ClientError, BotoCoreError) as error:
            self.line(
                BAD, f"The key is not accepted by AWS ({code_of(error)}). It may be switched off, deleted or wrong."
            )
            return

        # 2. Does the bucket exist, and may this key reach it?
        try:
            head = s3.head_bucket(Bucket=bucket)
            real = head.get("ResponseMetadata", {}).get("HTTPHeaders", {}).get("x-amz-bucket-region", region)
            self.line(OK, f"The bucket {bucket} exists and this key can reach it (bucket region: {real}).")
            if real != region:
                self.line(BAD, f"AWS_DEFAULT_REGION is {region} but the bucket is in {real}. Fix the region.")
        except (ClientError, BotoCoreError) as error:
            self.line(BAD, f"The bucket {bucket} is not reachable with this key ({code_of(error)}).")
            return

        # 3. What is inside?
        sample = []
        try:
            listing = s3.list_objects_v2(Bucket=bucket, MaxKeys=5)
            sample = [o["Key"] for o in listing.get("Contents", [])]
            if sample:
                self.line(OK, f"The key may list objects. First names: {', '.join(sample)}")
            else:
                self.line(INFO, "The key may list objects, and the bucket looks empty.")
        except (ClientError, BotoCoreError) as error:
            self.line(INFO, f"The key may not list objects ({code_of(error)}).")

        # 4. Is the bucket public? (picture links work for everyone only if it is)
        try:
            block = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
            on = all(block.get(k) for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy"))
            self.line(INFO, "Public access is " + ("BLOCKED for the bucket." if on else "NOT fully blocked."))
        except ClientError as error:
            self.line(INFO, f"Public access settings: {code_of(error)} (none set, or this key may not read them).")

        if sample:
            url = f"{(settings.AWS_URL or f'https://{bucket}.s3.{region}.amazonaws.com/').rstrip('/')}/{sample[0]}"
            try:
                request = urllib.request.Request(url, method="HEAD")  # noqa: S310 (an https address from our own .env)
                with urllib.request.urlopen(request, timeout=15) as reply:  # noqa: S310
                    self.line(OK, f"A file opens without signing in (HTTP {reply.status}): files are public.")
            except urllib.error.HTTPError as error:
                self.line(INFO, f"The first file does not open without signing in (HTTP {error.code}): not public.")
            except OSError as error:
                self.line(INFO, f"Could not test a public link ({type(error).__name__}).")

        # 5. May this key write? Only when asked: it uploads one tiny file and deletes it again.
        if options["write_test"]:
            key = f"healthcheck/{uuid.uuid4().hex}.txt"
            try:
                s3.put_object(Bucket=bucket, Key=key, Body=b"check", ContentType="text/plain")
                s3.delete_object(Bucket=bucket, Key=key)
                self.line(OK, "The key may write and delete (a test file was uploaded and removed).")
            except (ClientError, BotoCoreError) as error:
                self.line(INFO, f"The key may not write or delete ({code_of(error)}).")
        else:
            self.line(
                INFO, "Write access was not tested. Add --write-test to test it (uploads and deletes one tiny file)."
            )
