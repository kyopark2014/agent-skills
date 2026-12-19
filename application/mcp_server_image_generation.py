import base64
import json
import logging
import os
import random
import sys
from io import BytesIO
from typing import Optional
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

import boto3
from botocore.config import Config
from mcp.server.mcpserver import Context, MCPServer
from PIL import Image
from pydantic import Field

logging.basicConfig(
    level=logging.INFO,
    format='%(filename)s:%(lineno)d | %(message)s',
    handlers=[logging.StreamHandler(sys.stderr)]
)
logger = logging.getLogger("style-guide-server")

# Active Stability image model. In-Region is unsupported; use the US geo profile.
MODEL_ID = "us.stability.stable-image-style-guide-v1:0"
AWS_REGION = "us-west-2"

VALID_ASPECT_RATIOS = [
    "1:1", "16:9", "9:16", "21:9", "9:21",
    "2:3", "3:2", "4:5", "5:4",
]
MIN_IMAGE_SIDE = 64
MAX_IMAGE_PIXELS = 9_437_184
MIN_IMAGE_ASPECT = 1 / 2.5
MAX_IMAGE_ASPECT = 2.5

try:
    if aws_profile := os.environ.get('AWS_PROFILE'):
        bedrock_client = boto3.Session(
            profile_name=aws_profile, region_name=AWS_REGION
        ).client('bedrock-runtime', config=Config(read_timeout=120, retries={"max_attempts": 2}))
    else:
        bedrock_client = boto3.Session(region_name=AWS_REGION).client(
            'bedrock-runtime', config=Config(read_timeout=120, retries={"max_attempts": 2})
        )
except Exception as e:
    logger.error(f'Failed to create bedrock client: {e}')
    raise


WORKING_DIR = os.path.dirname(os.path.abspath(__file__))


def _artifacts_dir() -> str:
    """Per-user artifacts under {SESSION_STORAGE_DIR}/{user_id}/artifacts."""
    try:
        import utils
        user_id = (os.environ.get("AGENTCORE_USER_ID") or "").strip() or "default"
        return utils.ensure_user_artifacts_dir(user_id)
    except Exception:
        root = os.environ.get(
            "SESSION_STORAGE_DIR",
            os.path.join(WORKING_DIR, ".session_storage"),
        )
        fallback = os.path.join(root, "default", "artifacts")
        os.makedirs(fallback, exist_ok=True)
        return fallback


def _has_sharing_url() -> bool:
    """Check if sharing_url is configured in config.json."""
    try:
        import utils
        cfg = utils.load_config()
        return bool(cfg.get("sharing_url"))
    except Exception:
        return False


def _upload_to_s3(image_bytes: bytes, filename: str) -> Optional[str]:
    """Upload image bytes to S3 via chat.upload_to_s3 if available."""
    try:
        import chat
        url = chat.upload_to_s3(image_bytes, filename)
        if url and url.startswith("http"):
            logger.info(f"Uploaded to S3: {url}")
            return url
    except ImportError:
        logger.warning("chat module not available, skipping S3 upload")
    except Exception as e:
        logger.error(f"S3 upload failed: {e}")
    return None


def _strip_data_url(image_base64: str) -> str:
    raw = (image_base64 or "").strip()
    if raw.startswith("data:") and "," in raw:
        return raw.split(",", 1)[1]
    return raw


def _current_user_id() -> str:
    return (os.environ.get("AGENTCORE_USER_ID") or "").strip() or "default"


def _s3_key_from_image_ref(image_ref: str) -> str:
    raw = (image_ref or "").strip().split("?", 1)[0].split("#", 1)[0]
    if not raw:
        return ""
    for prefix in ("images", "docs", "artifacts"):
        marker = f"/{prefix}/"
        idx = raw.find(marker)
        if idx >= 0:
            return unquote(raw[idx + 1 :])
        if raw.startswith(f"{prefix}/"):
            return unquote(raw)
    file_name = unquote(raw.rsplit("/", 1)[-1])
    if not file_name:
        return ""
    return f"images/{_current_user_id()}/{file_name}"


def _load_image_from_url(image_url: str) -> bytes:
    request = Request(image_url, headers={"User-Agent": "agent-skills-image-generation"})
    with urlopen(request, timeout=30) as response:
        data = response.read()
    if not data:
        raise ValueError(f"이미지 URL이 비어 있습니다: {image_url}")
    return data


def _load_image_from_s3(image_ref: str) -> bytes:
    import utils

    cfg = utils.load_config()
    bucket = (cfg.get("s3_bucket") or "").strip()
    if not bucket:
        raise ValueError("s3_bucket is not configured")
    key = _s3_key_from_image_ref(image_ref)
    if not key:
        raise ValueError(f"S3 이미지 키를 확인할 수 없습니다: {image_ref}")
    region = cfg.get("region") or AWS_REGION
    s3_client = boto3.client("s3", region_name=region)
    logger.info("loading reference image from s3://%s/%s", bucket, key)
    return s3_client.get_object(Bucket=bucket, Key=key)["Body"].read()


def _load_image_bytes(
    image_base64: Optional[str] = None,
    image_path: Optional[str] = None,
) -> bytes:
    has_b64 = bool((image_base64 or "").strip())
    has_path = bool((image_path or "").strip())
    if not has_b64 and not has_path:
        raise ValueError("image_base64 또는 image_path 중 하나를 제공해야 합니다.")
    if has_b64 and has_path:
        raise ValueError("image_base64와 image_path 중 하나만 제공해야 합니다.")

    if has_path:
        path = image_path.strip()
        if os.path.isfile(path):
            with open(path, "rb") as f:
                return f.read()
        parsed = urlparse(path)
        if parsed.scheme in ("http", "https"):
            try:
                return _load_image_from_url(path)
            except Exception as url_error:
                logger.warning("HTTP image load failed (%s); trying S3: %s", path, url_error)
                return _load_image_from_s3(path)
        if path.startswith("images/") or path.startswith("docs/") or path.startswith("artifacts/"):
            return _load_image_from_s3(path)
        try:
            return _load_image_from_s3(path)
        except Exception as e:
            raise ValueError(f"이미지 파일을 찾을 수 없습니다: {path} ({e})") from e

    try:
        return base64.b64decode(_strip_data_url(image_base64), validate=False)
    except Exception as e:
        raise ValueError(f"image_base64 디코딩 실패: {e}") from e


def _prepare_style_image(image_bytes: bytes) -> str:
    """Normalize a reference image to Style Guide size and aspect limits."""
    try:
        img = Image.open(BytesIO(image_bytes))
        img.load()
    except Exception as e:
        raise ValueError(f"이미지를 열 수 없습니다: {e}") from e
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    elif img.mode == "RGBA":
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1])
        img = background

    width, height = img.size
    if width < 1 or height < 1:
        raise ValueError("이미지 크기가 올바르지 않습니다.")

    aspect = width / height
    if aspect < MIN_IMAGE_ASPECT or aspect > MAX_IMAGE_ASPECT:
        raise ValueError(
            f"이미지 비율 {width}x{height} 는 Style Guide 허용 범위"
            f"(1:2.5 ~ 2.5:1)를 벗어납니다."
        )

    if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
        scale = max(MIN_IMAGE_SIDE / width, MIN_IMAGE_SIDE / height)
        width = max(MIN_IMAGE_SIDE, int(round(width * scale)))
        height = max(MIN_IMAGE_SIDE, int(round(height * scale)))
        img = img.resize((width, height), Image.Resampling.LANCZOS)
        logger.info(f"Upscaled reference image to {width}x{height}")

    while width * height > MAX_IMAGE_PIXELS:
        width = max(MIN_IMAGE_SIDE, int(width * 0.8))
        height = max(MIN_IMAGE_SIDE, int(height * 0.8))
        img = img.resize((width, height), Image.Resampling.LANCZOS)
        logger.info(f"Downscaled reference image to {width}x{height}")

    buffer = BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _invoke_style_guide(request_body: dict) -> dict:
    response = bedrock_client.invoke_model(
        modelId=MODEL_ID,
        body=json.dumps(request_body),
        contentType="application/json",
        accept="application/json",
    )
    return json.loads(response["body"].read())


def _is_filtered(finish_reasons) -> bool:
    if not finish_reasons:
        return False
    reason = finish_reasons[0]
    if reason in (None, "", "CONTENT_FILTERED"):
        return reason == "CONTENT_FILTERED"
    return True


def _save_and_upload(result: dict, prefix: str = "style_guide") -> dict:
    """Process API result: check filtering, save/upload images, return structured response."""
    finish_reasons = result.get("finish_reasons", [])
    if _is_filtered(finish_reasons):
        return {
            "status": "error",
            "error": f"Content was filtered by the safety system: {finish_reasons[0]}",
            "path": [],
        }

    images = result.get("images", [])
    seeds = result.get("seeds", [])
    if not images:
        return {
            "status": "error",
            "error": "No images returned from the model.",
            "path": [],
        }

    use_s3 = _has_sharing_url()
    paths = []
    for img_b64 in images:
        image_bytes = base64.b64decode(img_b64)
        rand_id = ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=8))
        filename = f"{prefix}_{rand_id}.png"

        if use_s3:
            url = _upload_to_s3(image_bytes, filename)
            if url:
                paths.append(url)
                continue

        artifacts_dir = _artifacts_dir()
        local_path = os.path.join(artifacts_dir, filename)
        with open(local_path, "wb") as f:
            f.write(image_bytes)
        paths.append(local_path)
        logger.info(f"Saved to artifacts: {local_path}")

    seed = seeds[0] if seeds else None
    if isinstance(seed, str) and seed.isdigit():
        seed = int(seed)

    return {
        "status": "success",
        "path": paths,
        "seed": seed,
    }


def _generate_with_reference(
    prompt: str,
    image_base64: Optional[str],
    image_path: Optional[str],
    negative_prompt: Optional[str],
    aspect_ratio: str,
    fidelity: float,
    seed: Optional[int],
    prefix: str,
) -> dict:
    if not (prompt or "").strip():
        return {"status": "error", "error": "prompt is required.", "path": []}
    if aspect_ratio not in VALID_ASPECT_RATIOS:
        return {
            "status": "error",
            "error": f"Invalid aspect_ratio '{aspect_ratio}'. Valid: {VALID_ASPECT_RATIOS}",
            "path": [],
        }

    try:
        image_bytes = _load_image_bytes(image_base64, image_path)
        prepared_image = _prepare_style_image(image_bytes)
    except Exception as e:
        return {"status": "error", "error": str(e), "path": []}

    actual_seed = seed if seed is not None else random.randint(0, 4294967294)
    fidelity = max(0.0, min(1.0, float(fidelity)))
    request_body = {
        "prompt": prompt.strip(),
        "image": prepared_image,
        "aspect_ratio": aspect_ratio,
        "fidelity": fidelity,
        "seed": actual_seed,
        "output_format": "png",
    }
    if negative_prompt:
        request_body["negative_prompt"] = negative_prompt

    logger.info(
        "style_guide generate: prompt='%s...', aspect_ratio=%s, fidelity=%s, seed=%s, model=%s",
        prompt[:60],
        aspect_ratio,
        fidelity,
        actual_seed,
        MODEL_ID,
    )
    try:
        result = _invoke_style_guide(request_body)
        return _save_and_upload(result, prefix=prefix)
    except Exception as e:
        error_msg = f"Image generation failed: {e}"
        logger.error(error_msg)
        return {"status": "error", "error": error_msg, "path": []}


try:
    mcp = MCPServer(
        name="image_generation",
        instructions=(
            "You generate images with Stable Image Style Guide on Amazon Bedrock. "
            "A reference image is required. Provide image_path or image_base64 with the prompt. "
            "The output follows the visual style of the reference image."
        )
    )
    logger.info("MCP server initialized successfully")
except Exception as e:
    logger.error(f"MCP server init failed: {e}")
    raise


@mcp.tool(name='generate_image')
async def generate_image(
    ctx: Context,
    prompt: str = Field(
        description='Text description of the image to generate. Use descriptive English captions with details about subject, environment, lighting, camera angle, and style.'
    ),
    image_path: Optional[str] = Field(
        default=None,
        description='Reference image path, attached image URL, or S3 key. Provide image_path or image_base64.',
    ),
    image_base64: Optional[str] = Field(
        default=None,
        description='Base64-encoded reference image. Provide image_path or image_base64.',
    ),
    negative_prompt: Optional[str] = Field(
        default=None,
        description='Elements to exclude from the image (e.g., "blurry, low quality, distorted, bad anatomy")',
    ),
    aspect_ratio: str = Field(
        default="1:1",
        description='Output aspect ratio. Options: 1:1, 16:9, 9:16, 21:9, 9:21, 2:3, 3:2, 4:5, 5:4',
    ),
    fidelity: float = Field(
        default=0.5,
        description='How closely the output should follow the reference image style. 0.0=loose, 1.0=very close. Default 0.5.',
    ),
    seed: Optional[int] = Field(
        default=None,
        description='Seed for reproducibility (0-4294967294). Random if not specified.',
    ),
) -> dict:
    """Generate an image from a prompt and a required reference image.

    Uses Stable Image Style Guide. The reference image supplies visual style;
    the prompt describes the new scene. Provide either image_path or image_base64.

    Returns:
        dict with status, paths (list of image URLs or local paths), and seed used.
    """
    return _generate_with_reference(
        prompt=prompt,
        image_base64=image_base64,
        image_path=image_path,
        negative_prompt=negative_prompt,
        aspect_ratio=aspect_ratio,
        fidelity=fidelity,
        seed=seed,
        prefix="style_guide",
    )


@mcp.tool(name='generate_image_from_image')
async def generate_image_from_image(
    ctx: Context,
    prompt: str = Field(
        default="",
        description='Text description of the desired output image. (Required)',
    ),
    image_path: Optional[str] = Field(
        default=None,
        description='Source/reference image path, attached image URL, or S3 key. Provide image_path or image_base64.',
    ),
    image_base64: Optional[str] = Field(
        default=None,
        description='Base64-encoded source/reference image. Provide image_path or image_base64.',
    ),
    fidelity: float = Field(
        default=0.5,
        description='How closely the output should follow the reference image style. 0.0=loose, 1.0=very close. Default 0.5.',
    ),
    negative_prompt: Optional[str] = Field(
        default=None,
        description='Elements to exclude from the image.',
    ),
    aspect_ratio: str = Field(
        default="1:1",
        description='Output aspect ratio. Options: 1:1, 16:9, 9:16, 21:9, 9:21, 2:3, 3:2, 4:5, 5:4',
    ),
    seed: Optional[int] = Field(
        default=None,
        description='Seed for reproducibility (0-4294967294).',
    ),
) -> dict:
    """Generate a new image from a prompt and a required reference image.

    Uses Stable Image Style Guide. The reference image supplies visual style.

    Returns:
        dict with status, paths (list of image URLs or local paths), and seed used.
    """
    return _generate_with_reference(
        prompt=prompt,
        image_base64=image_base64,
        image_path=image_path,
        negative_prompt=negative_prompt,
        aspect_ratio=aspect_ratio,
        fidelity=fidelity,
        seed=seed,
        prefix="style_guide_i2i",
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
