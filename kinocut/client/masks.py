"""Client operations for image, luminance, and geometric masks."""

from __future__ import annotations

from ..models import EditResult


class ClientMasksMixin:
    """Preserve the mask family across canonical and compatibility clients."""

    def apply_mask(
        self,
        video: str,
        mask: str,
        feather: int = 5,
        output: str | None = None,
    ) -> EditResult:
        """Apply an image mask to a video with edge feathering."""
        from ..engine_mask import apply_mask

        return apply_mask(video, mask_path=mask, feather=feather, output_path=output)

    def luma_key(
        self,
        video: str,
        threshold: float = 0.5,
        output: str | None = None,
    ) -> EditResult:
        """Mask out dark regions based on luminance (brightness)."""
        from ..engine_advanced_mask import luma_key

        return luma_key(video, threshold=threshold, output_path=output)

    def shape_mask(
        self,
        video: str,
        shape: str = "circle",
        output: str | None = None,
        feather: int = 0,
    ) -> EditResult:
        """Apply a geometric shape mask (circle, rounded_rect, oval)."""
        from ..engine_advanced_mask import shape_mask

        return shape_mask(video, shape=shape, output_path=output, feather=feather)
