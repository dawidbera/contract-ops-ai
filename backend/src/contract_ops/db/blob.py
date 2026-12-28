"""Azure Blob Storage client supporting Azurite locally and Managed Identity in Azure."""

import re
from pathlib import PurePosixPath

from azure.core.exceptions import ResourceExistsError
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient, ContentSettings

from contract_ops.core.config import Settings

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class BlobStorageClient:
    """Wrapper around `azure-storage-blob` enforcing tenant-prefixed object keys.

    Uses connection-string authentication for local Azurite emulation and falls
    back to `DefaultAzureCredential` when `azure_storage_account_url` is set.
    """

    def __init__(self, settings: Settings) -> None:
        """Initialize the Azure BlobServiceClient from runtime settings.

        Args:
            settings: Application settings containing connection string or account URL.

        Raises:
            ValueError: If neither connection string nor account URL is configured.
        """
        self._container_name = settings.azure_storage_container
        if settings.azure_storage_connection_string:
            self._service_client = BlobServiceClient.from_connection_string(
                settings.azure_storage_connection_string
            )
        elif settings.azure_storage_account_url:
            self._service_client = BlobServiceClient(
                account_url=settings.azure_storage_account_url,
                credential=DefaultAzureCredential(),
            )
        else:
            raise ValueError(
                "Either azure_storage_connection_string or azure_storage_account_url is required."
            )

    @staticmethod
    def build_blob_path(tenant_id: str, matter_id: str, document_id: str, filename: str) -> str:
        """Build a sanitized, tenant-isolated blob key.

        Args:
            tenant_id: Owning tenant UUID string.
            matter_id: Owning matter UUID string.
            document_id: Document UUID string.
            filename: Original uploaded filename.

        Returns:
            str: Canonical path `tenants/{tenant_id}/matters/{matter_id}/{document_id}/{name}`.
        """
        base_name = PurePosixPath(filename.replace("\\", "/")).name or "document.bin"
        safe_name = _SAFE_FILENAME_RE.sub("_", base_name).strip("._") or "document.bin"
        return f"tenants/{tenant_id}/matters/{matter_id}/{document_id}/{safe_name}"

    def ensure_container(self) -> None:
        """Create the configured blob container if it does not already exist."""
        try:
            self._service_client.create_container(self._container_name)
        except ResourceExistsError:
            return

    def upload_bytes(self, blob_path: str, data: bytes, content_type: str) -> str:
        """Upload raw bytes to a tenant-scoped blob path.

        Args:
            blob_path: Target key inside the configured container.
            data: Raw file bytes to store.
            content_type: MIME content type metadata.

        Returns:
            str: Full blob URI string (`azblob://{container}/{blob_path}`).
        """
        self.ensure_container()
        blob_client = self._service_client.get_blob_client(
            container=self._container_name,
            blob=blob_path,
        )
        blob_client.upload_blob(
            data,
            overwrite=True,
            content_settings=ContentSettings(content_type=content_type),
        )
        return f"azblob://{self._container_name}/{blob_path}"

    def download_bytes(self, blob_path: str) -> bytes:
        """Download raw bytes from a stored blob path.

        Args:
            blob_path: Key inside the configured container or `azblob://` URI.

        Returns:
            bytes: Downloaded file bytes.
        """
        key = self.strip_uri_prefix(blob_path)
        blob_client = self._service_client.get_blob_client(
            container=self._container_name,
            blob=key,
        )
        return bytes(blob_client.download_blob().readall())

    def blob_exists(self, blob_path: str) -> bool:
        """Check whether a blob exists in the configured container.

        Args:
            blob_path: Key inside the configured container or `azblob://` URI.

        Returns:
            bool: True when the blob exists.
        """
        key = self.strip_uri_prefix(blob_path)
        blob_client = self._service_client.get_blob_client(
            container=self._container_name,
            blob=key,
        )
        return bool(blob_client.exists())

    def strip_uri_prefix(self, blob_uri_or_path: str) -> str:
        """Normalize an `azblob://{container}/...` URI to its relative blob key.

        Args:
            blob_uri_or_path: Either a relative path or `azblob://` URI.

        Returns:
            str: Container-relative blob key.
        """
        prefix = f"azblob://{self._container_name}/"
        if blob_uri_or_path.startswith(prefix):
            return blob_uri_or_path[len(prefix) :]
        return blob_uri_or_path
