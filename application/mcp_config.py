import logging
import sys
import utils
import os
import json
import shutil
import boto3

logging.basicConfig(
    level=logging.INFO,  # Default to INFO level
    format='%(filename)s:%(lineno)d | %(message)s',
    handlers=[
        logging.StreamHandler(sys.stderr)
    ]
)
logger = logging.getLogger("mcp-config")

script_dir = os.path.dirname(os.path.abspath(__file__))
config_path = os.path.join(script_dir, "config.json")

config = utils.load_config()

region = config["region"] if "region" in config else "us-west-2"
projectName = config["projectName"] if "projectName" in config else "mcp"
workingDir = os.path.dirname(os.path.abspath(__file__))
# 상위 디렉토리의 contents 폴더 경로 추가
parent_dir = os.path.dirname(workingDir)
contents_dir = os.path.join(parent_dir, "contents")
# sibling agentic-work/MCP/agentic-work-context (Skills over MCP for AWS Context)
_src_root = os.path.dirname(parent_dir)
_agentic_work_root = os.path.join(_src_root, "agentic-work")
_agentic_work_context_dir = os.path.join(
    _agentic_work_root, "MCP", "agentic-work-context"
)
_agentic_work_context_server = os.path.join(
    _agentic_work_context_dir, "mcp_server_agentic_work_context.py"
)
_agentic_work_context_local_config = os.path.join(
    _agentic_work_context_dir, "config.json"
)
logger.info(f"workingDir: {workingDir}")
logger.info(f"contents_dir: {contents_dir}")
logger.info(f"agentic_work_context_dir: {_agentic_work_context_dir}")

# AgentCore forwards this header to the last30days MCP container.
LAST30DAYS_SCRAPECREATORS_HEADER = (
    "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Scrapecreators-Api-Key"
)


def last30days_mcp_headers() -> dict[str, str]:
    """Forward host-loaded SCRAPECREATORS_API_KEY to the last30days MCP runtime."""
    key = (os.environ.get("SCRAPECREATORS_API_KEY") or "").strip()
    if not key:
        logger.info("last30days MCP: SCRAPECREATORS_API_KEY is not set on host")
        return {}
    logger.info("last30days MCP: forwarding host SCRAPECREATORS_API_KEY")
    return {LAST30DAYS_SCRAPECREATORS_HEADER: key}

mcp_user_config = {}    

def get_secret_value(secret_name):
    session = boto3.Session()
    client = session.client('secretsmanager', region_name=region)
    
    try:
        response = client.get_secret_value(SecretId=secret_name)
        return response['SecretString']
    except client.exceptions.ResourceNotFoundException:
        logger.info(f"Secret not found, creating new secret: {secret_name}")
        try:
            # Create secret value with bearer_key 
            secret_value = {
                "key": secret_name,
                "value": "need to update"
            }
            
            # Convert to JSON string
            secret_string = json.dumps(secret_value)

            client.create_secret(
                Name=secret_name,
                SecretString=secret_string,  
                Description=f"secret key and token for {secret_name}"
            )
            logger.info(f"Secret created: {secret_name}. Please update it with the actual value.")
            return None
        except Exception as create_error:
            logger.error(f"Failed to create secret: {create_error}")
            return None
    except Exception as e:
        logger.error(f"Error getting secret value: {e}")
        return None

def get_agentcore_gateway_mcp_url(gateway_name: str, gateway_region: str) -> str | None:
    client = boto3.client("bedrock-agentcore-control", region_name=gateway_region)
    try:
        response = client.list_gateways()
        for item in response.get("items", []):
            if item.get("name") != gateway_name:
                continue

            gateway_id = item["gatewayId"]
            gateway = client.get_gateway(gatewayIdentifier=gateway_id)
            return gateway["gatewayUrl"].rstrip("/")
    except Exception as e:
        logger.error(f"Error resolving AgentCore gateway URL for {gateway_name}: {e}")

    return None


def _runtime_mcp_url_from_arn(arn: str, mcp_region: str) -> str:
    encoded = arn.replace(":", "%3A").replace("/", "%2F")
    return (
        f"https://bedrock-agentcore.{mcp_region}.amazonaws.com/runtimes/"
        f"{encoded}/invocations?qualifier=DEFAULT"
    )


def get_use_vault_mcp_url() -> str | None:
    """Streamable-HTTP URL for ob-note use-vault AgentCore Runtime MCP (CUSTOM_JWT)."""
    configured = (
        config.get("use_vault_mcp_url")
        or os.environ.get("use_vault_mcp_url")
        or os.environ.get("USE_VAULT_MCP_URL")
        or ""
    ).strip()
    if configured:
        return configured

    arn = (
        config.get("use_vault_mcp_runtime_arn")
        or os.environ.get("use_vault_mcp_runtime_arn")
        or ""
    ).strip()
    if not arn:
        return None
    r = (
        config.get("use_vault_mcp_region")
        or config.get("region")
        or region
        or "us-west-2"
    )
    return _runtime_mcp_url_from_arn(arn, r)


def get_korea_weather_mcp_url() -> str | None:
    """Streamable-HTTP URL for korea-weather AgentCore Runtime MCP (IAM SigV4)."""
    configured = (
        config.get("korea_weather_mcp_url")
        or os.environ.get("korea_weather_mcp_url")
        or os.environ.get("KOREA_WEATHER_MCP_URL")
        or ""
    ).strip()
    if configured:
        return configured

    arn = (
        config.get("korea_weather_mcp_runtime_arn")
        or os.environ.get("korea_weather_mcp_runtime_arn")
        or os.environ.get("KOREA_WEATHER_MCP_RUNTIME_ARN")
        or ""
    ).strip()
    if not arn:
        return None
    r = (
        config.get("korea_weather_mcp_region")
        or config.get("region")
        or region
        or "us-west-2"
    )
    return _runtime_mcp_url_from_arn(arn, r)


def get_local_proxy_mcp_url() -> str | None:
    """Streamable-HTTP URL for local-proxy AgentCore Runtime MCP (IAM SigV4)."""
    configured = (
        config.get("local_proxy_mcp_url")
        or os.environ.get("local_proxy_mcp_url")
        or os.environ.get("LOCAL_PROXY_MCP_URL")
        or ""
    ).strip()
    if configured:
        return configured

    arn = (
        config.get("local_proxy_mcp_runtime_arn")
        or os.environ.get("local_proxy_mcp_runtime_arn")
        or os.environ.get("LOCAL_PROXY_MCP_RUNTIME_ARN")
        or ""
    ).strip()
    if not arn:
        return None
    r = (
        config.get("local_proxy_mcp_region")
        or config.get("region")
        or region
        or "us-west-2"
    )
    return _runtime_mcp_url_from_arn(arn, r)


def get_youtube_advisor_mcp_url() -> str | None:
    """Streamable-HTTP URL for youtube-advisor AgentCore Runtime MCP (IAM SigV4)."""
    configured = (
        config.get("youtube_advisor_mcp_url")
        or os.environ.get("youtube_advisor_mcp_url")
        or os.environ.get("YOUTUBE_ADVISOR_MCP_URL")
        or ""
    ).strip()
    if configured:
        return configured

    arn = (
        config.get("youtube_advisor_mcp_runtime_arn")
        or os.environ.get("youtube_advisor_mcp_runtime_arn")
        or os.environ.get("YOUTUBE_ADVISOR_MCP_RUNTIME_ARN")
        or ""
    ).strip()
    if not arn:
        return None
    r = (
        config.get("youtube_advisor_mcp_region")
        or config.get("region")
        or region
        or "us-west-2"
    )
    return _runtime_mcp_url_from_arn(arn, r)


def get_last30days_mcp_url() -> str | None:
    """Streamable-HTTP URL for last30days AgentCore Runtime MCP (IAM SigV4).

    Same runtime as agentic-work (agent-runtime/.../last30days).
    """
    configured = (
        config.get("last30days_mcp_url")
        or os.environ.get("last30days_mcp_url")
        or os.environ.get("LAST30DAYS_MCP_URL")
        or ""
    ).strip()
    if configured:
        return configured

    arn = (
        config.get("last30days_mcp_runtime_arn")
        or os.environ.get("last30days_mcp_runtime_arn")
        or os.environ.get("LAST30DAYS_MCP_RUNTIME_ARN")
        or ""
    ).strip()
    if not arn:
        return None
    r = (
        config.get("last30days_mcp_region")
        or config.get("region")
        or region
        or "us-west-2"
    )
    return _runtime_mcp_url_from_arn(arn, r)


def _mcp_cfg_value(data: dict, *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _read_json_file(path: str) -> dict:
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.warning("Failed reading %s: %s", path, e)
        return {}


def _is_official_aws_context_mcp_url(url: str) -> bool:
    return "context-mcp." in (url or "") and ".api.aws/" in (url or "")


def _resolve_agentic_work_context_config_path() -> str | None:
    """Prefer agentic-work-context config.json for local stdio MCP."""
    env = (os.environ.get("AWS_CONTEXT_CONFIG") or "").strip()
    if env and os.path.isfile(env):
        return env
    for candidate in (
        _agentic_work_context_local_config,
        os.path.join(_agentic_work_root, "aws_context_config.json"),
        os.path.join(_agentic_work_root, "application", "config.json"),
        os.path.join(workingDir, "config.json"),
    ):
        data = _read_json_file(candidate)
        if data.get("agent_context_id"):
            return candidate
    return None


def get_aws_context_mcp_url() -> str | None:
    """Streamable-HTTP URL for agentic-work/MCP/agentic-work-context."""
    configured = (
        config.get("agentic_work_context_mcp_url")
        or os.environ.get("agentic_work_context_mcp_url")
        or os.environ.get("AGENTIC_WORK_CONTEXT_MCP_URL")
        or ""
    ).strip()
    if configured and not _is_official_aws_context_mcp_url(configured):
        return configured.rstrip("/")

    for sibling_cfg in (
        _agentic_work_context_local_config,
        os.path.join(_agentic_work_root, "aws_context_config.json"),
        os.path.join(_agentic_work_root, "application", "config.json"),
    ):
        data = _read_json_file(sibling_cfg)
        url = _mcp_cfg_value(
            data,
            "agentic_work_context_mcp_url",
            "mcp_url",
        )
        if url and not _is_official_aws_context_mcp_url(url):
            return url.rstrip("/")
        arn = _mcp_cfg_value(
            data,
            "agentic_work_context_mcp_runtime_arn",
            "agent_runtime_arn",
        )
        r = (
            data.get("agentic_work_context_mcp_region")
            or data.get("region")
            or region
            or "us-west-2"
        )
        if arn:
            return _runtime_mcp_url_from_arn(arn, r)

    r = (
        config.get("agentic_work_context_mcp_region")
        or config.get("region")
        or region
        or "us-west-2"
    )
    arn = (
        config.get("agentic_work_context_mcp_runtime_arn")
        or os.environ.get("agentic_work_context_mcp_runtime_arn")
        or os.environ.get("AGENTIC_WORK_CONTEXT_MCP_RUNTIME_ARN")
        or ""
    ).strip()
    if not arn:
        return None
    return _runtime_mcp_url_from_arn(arn, r)


def get_aws_context_agent_context_id() -> str:
    """Default Agent Context used by agentic-work-context MCP."""
    sibling = _read_json_file(_agentic_work_context_local_config) or _read_json_file(
        os.path.join(_agentic_work_root, "aws_context_config.json")
    )
    return (
        _mcp_cfg_value(sibling, "agent_context_id")
        or config.get("agent_context_id")
        or os.environ.get("agent_context_id")
        or os.environ.get("AGENT_CONTEXT_ID")
        or ""
    ).strip()


def get_aws_context_agent_context_name() -> str:
    sibling = _read_json_file(_agentic_work_context_local_config) or _read_json_file(
        os.path.join(_agentic_work_root, "aws_context_config.json")
    )
    return (
        _mcp_cfg_value(sibling, "agent_context_name")
        or config.get("agent_context_name")
        or os.environ.get("agent_context_name")
        or "agentic-work-context"
    ).strip()


def load_config(mcp_type):
    # Display-name aliases (aligned with agentic-work mcp.list)
    if mcp_type == "aws-document":
        mcp_type = "aws_documentation"
    elif mcp_type == "trade info":
        mcp_type = "trade_info"
    elif mcp_type == "AWS Sentral (Employee)":
        mcp_type = "aws_sentral"
    elif mcp_type == "AWS Outlook (Employee)":
        mcp_type = "aws_outlook"
    elif mcp_type == "AWS Slack (Employee)":
        mcp_type = "aws_slack"
    elif mcp_type == "AWS Loop (Employee)":
        mcp_type = "aws_loop"

    if mcp_type == "tavily":
        return {
            "mcpServers": {
                "tavily-search": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_tavily.py"
                    ]
                }
            }
        }
        
    elif mcp_type == "use-aws": 
        return {
            "mcpServers": {
                "use-aws": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_use_aws.py"
                    ]
                }
            }
        }

    elif mcp_type == "terminal (MAC)":
        return {
            "mcpServers": {
                "iterm-mcp": {
                    "command": "npx",
                    "args": [
                        "-y",
                        "iterm-mcp"
                    ]
                }
            }
        }
    
    elif mcp_type == "terminal (linux)":
        return {
            "mcpServers": {
                "terminal-control": {
                    "command": "terminal-control-mcp",
                    "args": [],
                    "env": {
                        "TERMINAL_CONTROL_SECURITY_LEVEL": "low"  # "off", "low", "medium", "high" 중 선택
                    }
                }
            }
        }    
    
    elif mcp_type == "filesystem":
        parent_dir = os.path.dirname(workingDir)
        contents_dir = os.path.join(parent_dir, "contents")
        return {
            "mcpServers": {
                "filesystem": {
                    "command": "npx",
                    "args": [
                        "-y",
                        "@modelcontextprotocol/server-filesystem",
                        f"{parent_dir}",
                        f"{workingDir}",
                        f"{contents_dir}"
                    ]
                }
            }
        }    
    
    elif mcp_type == "aws_documentation":
        # Prefer preinstalled binary (pip / uv tool install) over uvx so
        # each agent init does not re-resolve and install 40+ packages.
        env = {"FASTMCP_LOG_LEVEL": "ERROR"}
        command = shutil.which("awslabs.aws-documentation-mcp-server")
        args: list[str] = []
        if not command:
            logger.warning(
                "awslabs.aws-documentation-mcp-server is not preinstalled; "
                "falling back to uvx (install once with: "
                "uv tool install awslabs.aws-documentation-mcp-server)"
            )
            command = "uvx"
            args = ["awslabs.aws-documentation-mcp-server"]
        return {
            "mcpServers": {
                "awslabs.aws-documentation-mcp-server": {
                    "command": command,
                    "args": args,
                    "env": env,
                }
            }
        }

    elif mcp_type == "trade_info":
        return {
            "mcpServers": {
                "trade_info": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_trade_info.py"
                    ]
                }
            }
        }

    elif mcp_type == "web_fetch":
        # Now an in-process tool set (web_fetch_tools.py), always attached via
        # get_builtin_tools(); no MCP server is started for it.
        return {}
    
    elif mcp_type == "text_extraction":
        return {
            "mcpServers": {
                "text_extraction": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_text_extraction.py"]
                }
            }
        }

    elif mcp_type == "conversation-map":
        return {
            "mcpServers": {
                "conversation-map": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_conversation_map.py"],
                    "env": {
                        "PYTHONPATH": workingDir,
                        # AGENTCORE_USER_ID is injected at runtime in chat.create_agent()
                    },
                }
            }
        }
    
    elif mcp_type == "outlook":
        secret_name = f"outlook-mcp-user-email"
        secret_value = json.loads(get_secret_value(secret_name))
        OUTLOOK_MCP_USER_EMAIL = secret_value['value']
        if not OUTLOOK_MCP_USER_EMAIL:
            logger.info(f"No outlook user email found in secret manager")
            return {}
        else:
            logger.info(f"outlook user email: {OUTLOOK_MCP_USER_EMAIL}")
            return {
                "mcpServers": {
                    "outlook": {
                        "command": sys.executable or "python",
                        "args": [f"{workingDir}/outlook-mac/outlook_mcp.py"],
                        "env":{
                            "USER_EMAIL":OUTLOOK_MCP_USER_EMAIL,
                            "OUTLOOK_MCP_LOG_LEVEL":"INFO"
                        }
                    }
                }
            }
    
    elif mcp_type == "slack":
        slack_token = os.environ.get("SLACK_BOT_TOKEN", "")
        slack_team = os.environ.get("SLACK_TEAM_ID", "")
        if not slack_token:
            logger.info(
                "Slack MCP skipped: SLACK_BOT_TOKEN not set. "
                "Configure AWS Secrets Manager secret slackapikey "
                "or set SLACK_BOT_TOKEN in the environment."
            )
            return {}
        return {
            "mcpServers": {
                "slack": {
                    "command": "npx",
                    "args": [
                        "-y",
                        "@modelcontextprotocol/server-slack"
                    ],
                    "env": {
                        "SLACK_BOT_TOKEN": slack_token,
                        "SLACK_TEAM_ID": slack_team
                    }
                }
            }
        }
    
    elif mcp_type == "notion":
        return {
            "mcpServers": {
                "notionApi": {
                    "command": "npx",
                    "args": ["-y", "@notionhq/notion-mcp-server"],
                    "env": {
                        "NOTION_TOKEN": utils.notion_api_key
                    }
                }
            }
        }    

    elif mcp_type == "gog":
        return {
            "mcpServers": {
                "gog": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_gog.py"]
                }
            }
        }
    
    elif mcp_type == "obsidian":
        return {
            "mcpServers": {
                "obsidian": {
                    "command": "npx",
                    "args": ["-y", "obsidian-mcp", os.path.expanduser("~/Documents/memo")]
                }
            }
        }
    
    elif mcp_type == "aws_sentral":
        return {
            "mcpServers": {
                "aws_sentral": {
                "command": os.path.expanduser("~/.toolbox/bin/aws-sentral-mcp"),
                "args": []
                }
            }
        }

    elif mcp_type == "aws_outlook":
        return {
            "mcpServers": {
                "aws_outlook": {
                    "command": os.path.expanduser("~/.toolbox/bin/aws-outlook-mcp"),
                    "args": []
                }
            }
        }   
        
    elif mcp_type == "browser-use":
        return {
            "mcpServers": {
                "mcp-browser-use": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_brower_use.py"]
                }
            }
        }

    elif mcp_type in ("mac-operator", "macos_automator", "macos-automator"):
        return {
            "mcpServers": {
                "mac-operator": {
                    "command": "python",
                    "args": [f"{workingDir}/mcp_server_mac_operator.py"],
                    "env": {
                        "PYTHONPATH": workingDir,
                    },
                }
            }
        }
    
    elif mcp_type == "aws_slack":
        return {
            "mcpServers" : {
                "slack-mcp" : {
                "command" : "slack-mcp",
                "args" : [ ]
                }
            }
        }
    
    elif mcp_type == "aws_loop":
        return {
            "mcpServers" : {
                "loop-mcp" : {
                    "command" : "loop-mcp",
                    "args" : [ ]
                }
            }
        }

    elif mcp_type == "websearch":
        gateway_url = get_agentcore_gateway_mcp_url("agent-gateway", "us-west-2")
        if not gateway_url:
            logger.info(
                "AgentCore gateway websearch MCP skipped: "
                "agent-gateway not found in us-west-2."
            )
            return {}
        return {
            "mcpServers": {
                "agent-gateway": {
                    "type": "streamable_http",
                    "url": gateway_url,
                    "auth_type": "aws_sigv4",
                    "auth_region": "us-west-2",
                    "auth_service": "bedrock-agentcore",
                }
            }
        }

    elif mcp_type == "use-vault":
        mcp_url = get_use_vault_mcp_url()
        if not mcp_url:
            logger.info(
                "use-vault MCP skipped: use_vault_mcp_url / "
                "use_vault_mcp_runtime_arn not configured."
            )
            return {}
        return {
            "mcpServers": {
                "use-vault": {
                    "type": "streamable_http",
                    "url": mcp_url,
                    # Runtime inbound auth is CUSTOM_JWT (agentic-work Cognito).
                    "auth_type": "cognito_jwt",
                }
            }
        }

    elif mcp_type in (
        "agentic-work-context",
        "agentic_work_context",
        "aws-context-mcp",
        "aws_context_mcp",
        "aws context mcp",
        "aws-context",
        "search-context",
        "context",
    ):
        # agentic-work/MCP/agentic-work-context (AgentCore Runtime, CUSTOM_JWT).
        # Old UI names (aws-context-mcp) stay as aliases for saved tasks.
        mcp_url = get_aws_context_mcp_url()
        if mcp_url:
            logger.info("Using agentic-work-context AgentCore Runtime: %s", mcp_url)
            return {
                "mcpServers": {
                    "agentic-work-context": {
                        "type": "streamable_http",
                        "url": mcp_url,
                        "auth_type": "cognito_jwt",
                    }
                }
            }
        if not os.path.isfile(_agentic_work_context_server):
            logger.info(
                "agentic-work-context MCP skipped: AgentCore URL missing and local "
                "server not found at %s",
                _agentic_work_context_server,
            )
            return {}
        cfg_path = _resolve_agentic_work_context_config_path()
        if not cfg_path:
            logger.info(
                "agentic-work-context MCP skipped: Agent Context config.json not found "
                "under agentic-work/MCP/agentic-work-context."
            )
            return {}
        env = {
            "AWS_CONTEXT_CONFIG": cfg_path,
            "PYTHONPATH": _agentic_work_context_dir,
            "MCP_TRANSPORT": "stdio",
        }
        existing = os.environ.get("PYTHONPATH")
        if existing:
            env["PYTHONPATH"] = f"{_agentic_work_context_dir}{os.pathsep}{existing}"
        logger.info(
            "Using local agentic-work-context stdio MCP cfg=%s",
            cfg_path,
        )
        return {
            "mcpServers": {
                "agentic-work-context": {
                    "command": sys.executable or "python3",
                    "args": [_agentic_work_context_server],
                    "env": env,
                }
            }
        }

    elif mcp_type == "pubmed":
        return {
            "mcpServers": {
                "pubmed": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_pubmed.py"
                    ]
                }
            }
        }

    elif mcp_type == "chembl":
        return {
            "mcpServers": {
                "chembl": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_chembl.py"
                    ]
                }
            }
        }

    elif mcp_type == "clinicaltrial":
        return {
            "mcpServers": {
                "clinicaltrial": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_clinicaltrial.py"
                    ]
                }
            }
        }

    elif mcp_type == "arxiv-manual":
        return {
            "mcpServers": {
                "arxiv-manual": {
                    "command": "python",
                    "args": [
                        f"{workingDir}/mcp_server_arxiv.py"
                    ]
                }
            }
        }

    elif mcp_type in ("korea-weather", "weather"):
        # Remote AgentCore Runtime (agentic-work korea-weather). Legacy UI
        # name "weather" maps to the same endpoint.
        mcp_url = get_korea_weather_mcp_url()
        if not mcp_url:
            logger.info(
                "korea-weather MCP skipped: korea_weather_mcp_url / "
                "korea_weather_mcp_runtime_arn not configured."
            )
            return {}
        auth_region = (
            config.get("korea_weather_mcp_region")
            or config.get("region")
            or region
            or "us-west-2"
        )
        return {
            "mcpServers": {
                "korea-weather": {
                    "type": "streamable_http",
                    "url": mcp_url,
                    "auth_type": "aws_sigv4",
                    "auth_region": auth_region,
                    "auth_service": "bedrock-agentcore",
                }
            }
        }

    elif mcp_type in ("local-proxy", "local_proxy"):
        mcp_url = get_local_proxy_mcp_url()
        if not mcp_url:
            logger.info(
                "local-proxy MCP skipped: local_proxy_mcp_url / "
                "local_proxy_mcp_runtime_arn not configured."
            )
            return {}
        auth_region = (
            config.get("local_proxy_mcp_region")
            or config.get("region")
            or region
            or "us-west-2"
        )
        return {
            "mcpServers": {
                "local-proxy": {
                    "type": "streamable_http",
                    "url": mcp_url,
                    "auth_type": "aws_sigv4",
                    "auth_region": auth_region,
                    "auth_service": "bedrock-agentcore",
                }
            }
        }

    elif mcp_type in ("youtube-advisor", "youtube_advisor"):
        mcp_url = get_youtube_advisor_mcp_url()
        if not mcp_url:
            logger.info(
                "youtube-advisor MCP skipped: youtube_advisor_mcp_url / "
                "youtube_advisor_mcp_runtime_arn not configured."
            )
            return {}
        auth_region = (
            config.get("youtube_advisor_mcp_region")
            or config.get("region")
            or region
            or "us-west-2"
        )
        return {
            "mcpServers": {
                "youtube-advisor": {
                    "type": "streamable_http",
                    "url": mcp_url,
                    "auth_type": "aws_sigv4",
                    "auth_region": auth_region,
                    "auth_service": "bedrock-agentcore",
                }
            }
        }

    elif mcp_type in ("last30days", "last-30-days", "last_30_days"):
        # Remote AgentCore Runtime (agent-runtime/.../last30days).
        mcp_url = get_last30days_mcp_url()
        if not mcp_url:
            logger.info(
                "last30days MCP skipped: last30days_mcp_url / "
                "last30days_mcp_runtime_arn not configured."
            )
            return {}
        auth_region = (
            config.get("last30days_mcp_region")
            or config.get("region")
            or region
            or "us-west-2"
        )
        return {
            "mcpServers": {
                "last30days": {
                    "type": "streamable_http",
                    "url": mcp_url,
                    "auth_type": "aws_sigv4",
                    "auth_region": auth_region,
                    "auth_service": "bedrock-agentcore",
                    "headers": last30days_mcp_headers(),
                }
            }
        }

    elif mcp_type in ("notion-remote", "notion remote", "notion_remote"):
        # Notion hosted MCP (OAuth bearer injected per request; see notion_bearer_auth.py).
        return {
            "mcpServers": {
                "notion-remote": {
                    "type": "streamable_http",
                    "url": "https://mcp.notion.com/mcp",
                    "auth_type": "notion_bearer",
                }
            }
        }

    elif mcp_type in ("agent-gateway", "managed_agent_gateway"):
        # AgentCore Gateway (IAM / SigV4), us-west-2.
        return {
            "mcpServers": {
                "agent-gateway": {
                    "type": "streamable_http",
                    "url": "https://agent-gateway-ijrghlyzdu.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp",
                    "auth_type": "aws_sigv4",
                    "auth_region": "us-west-2",
                    "auth_service": "bedrock-agentcore",
                }
            }
        }

    elif mcp_type in ("excalidraw", "excalidraw-mcp", "excalidraw mcp"):
        # Open-source Excalidraw MCP Apps (no auth). Diagram UI via ui://excalidraw/...
        # https://mcp.excalidraw.com/mcp — Plus workspace MCP is a different endpoint.
        return {
            "mcpServers": {
                "excalidraw": {
                    "type": "streamable_http",
                    "url": "https://mcp.excalidraw.com/mcp",
                }
            }
        }

    elif mcp_type == "사용자 설정":
        return mcp_user_config

def load_selected_config(mcp_servers: dict):
    logger.info(f"mcp_servers: {mcp_servers}")
    
    loaded_config = {}
    for server in mcp_servers:
        config = load_config(server)
        if config:
            loaded_config.update(config["mcpServers"])
    return {
        "mcpServers": loaded_config
    }
