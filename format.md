# 퇴사자 계정 동기화

> AWSome AI Gateway — Cognito User Pool에 Entra ID를 federation(SAML/OIDC)으로 연결했을 때, Entra ID에서 퇴사 등으로 계정이 비활성화되면 Cognito에 자동 반영되는지 정리합니다.  
> 관련 노트: [Entra ID 설정](https://vault.my-agentic-ai.click/?note=Project%2FAWSome+AI+Gateway%2FEntra+ID%2FEntra+ID+%EC%84%A4%EC%A0%95.md) · [IdP 연동 가이드](https://vault.my-agentic-ai.click/?note=Project%2FAWSome+AI+Gateway%2FEntra+ID%2FIdP+%EC%97%B0%EB%8F%99+%EA%B0%80%EC%9D%B4%EB%93%9C.md) · [Access Token vs ID Token](https://vault.my-agentic-ai.click/?note=Project%2FAWSome+AI+Gateway%2FEntra+ID%2FAccess+Token+vs+ID+Token.md) · [Cognito JWKS](https://vault.my-agentic-ai.click/?note=Project%2FAWSome+AI+Gateway%2FEntra+ID%2FCognito+JWKS.md)

## 목차

- [결론](#결론)
- [1. 동기화되지 않는 이유](#1-동기화되지-않는-이유)
- [2. 퇴사 후 실제로 일어나는 일](#2-퇴사-후-실제로-일어나는-일)
- [3. 대응 방안](#3-대응-방안)
  - [① 토큰 유효기간 줄이기](#-토큰-유효기간-줄이기)
  - [② 퇴사 이벤트를 받아 자동으로 차단](#-퇴사-이벤트를-받아-자동으로-차단)
  - [③ Pre Token Generation Lambda에서 상태 확인](#-pre-token-generation-lambda에서-상태-확인)
- [4. 주의: 이미 발급된 Access Token은 즉시 무효화되지 않음](#4-주의-이미-발급된-access-token은-즉시-무효화되지-않음)
- [5. 권장 구성 요약](#5-권장-구성-요약)
- [참고 문서](#참고-문서)

## 결론

**자동으로 동기화되지 않습니다.** Entra ID에서 계정을 비활성화하거나 삭제해도 Cognito User Pool에는 아무 알림이 가지 않습니다. 퇴사자는 이미 받은 Cognito 토큰이 만료될 때까지 계속 사용할 수 있습니다.

## 1. 동기화되지 않는 이유

Cognito가 Entra ID를 federation으로 연결하면 사용자는 **JIT(Just-In-Time) 방식**으로 만들어집니다.

```
[최초 로그인] 사용자 → Cognito → Entra ID 인증 → Cognito가 사용자 자동 생성
                                                (상태: EXTERNAL_PROVIDER)
                                              → Cognito가 자체 토큰 발급
```

- Cognito가 Entra ID와 통신하는 시점은 **사용자가 로그인할 때뿐**입니다. 속성 매핑도 이때만 갱신됩니다.
- Cognito User Pool은 **SCIM 프로비저닝을 지원하지 않습니다.** IAM Identity Center는 SCIM을 지원하지만 Cognito는 아닙니다.
- Cognito가 발급한 **Refresh Token으로 토큰을 갱신할 때 Cognito는 Entra ID에 다시 묻지 않습니다.** 갱신은 Cognito 안에서만 처리됩니다.

## 2. 퇴사 후 실제로 일어나는 일


| 항목                           | 퇴사 처리(Entra ID 비활성화) 후                        |
| ---------------------------- | --------------------------------------------- |
| Entra ID로 새로 로그인             | ❌ 차단됨 (Entra ID에서 인증 실패)                      |
| Cognito User Pool의 사용자 레코드   | ⚠️ 그대로 남아 있음 (Enabled 상태)                     |
| 이미 발급된 Cognito Refresh Token | ⚠️ **만료 전까지 유효** (기본 30일, 60분\~10년 범위로 설정 가능) |
| 이미 발급된 Access/ID Token       | ⚠️ 만료 전까지 유효 (기본 1시간)                         |
| Gateway의 `CUSTOM_JWT` 검증     | ⚠️ 서명과 `exp`만 확인하므로 통과                        |


> 예: Claude Code 같은 클라이언트가 Refresh Token을 가지고 있으면, 퇴사 후에도 최대 30일 동안 AgentCore Gateway / AI Gateway를 호출할 수 있습니다.

## 3. 대응 방안

### ① 토큰 유효기간 줄이기

바로 적용할 수 있는 기본 대책입니다.

- App Client에서 **Refresh Token 유효기간을 짧게** 설정합니다 (최소 60분, 예: 8\~12시간 또는 1일).
- **Access Token은 5\~15분** 정도로 설정합니다.
- **Refresh token rotation**을 켭니다 (AWS 권장 보안 설정).
  - rotation을 켜도 유효기간은 연장되지 않습니다. 최초 로그인 시점부터 `RefreshTokenValidity`가 지나면 다시 인증해야 합니다.
  - rotation을 켜면 `REFRESH_TOKEN_AUTH` 흐름은 쓸 수 없고, `GetTokensFromRefreshToken` API 또는 `/oauth2/token`의 `refresh_token` grant를 써야 합니다.
- 대신 사용자가 더 자주 다시 로그인해야 합니다.

```json
"RefreshTokenRotation" : {
   "Feature" : "ENABLED",
   "RetryGracePeriodSeconds" : 10
}
```

### ② 퇴사 이벤트를 받아 자동으로 차단

근본 대책입니다. Entra ID 쪽 이벤트를 받아 Cognito에서 처리하는 파이프라인을 직접 만들어야 합니다.

```
Entra ID (계정 비활성화/삭제)
   │  ① Microsoft Graph change notification (users 리소스 구독)
   │  ② 또는 Entra ID Provisioning → 직접 만든 SCIM 엔드포인트
   ▼
API Gateway + Lambda
   ├─ AdminUserGlobalSignOut  → 해당 사용자의 Refresh Token 전부 무효화
   └─ AdminDisableUser / AdminDeleteUser → Cognito 사용자 비활성화/삭제
```

- Cognito 사용자명은 `EntraID_xxxx` 형식(`<IdP이름>_<sub 또는 NameID>`)이므로, Entra의 objectId(`oid`)와 어떻게 매핑할지 미리 정해 두어야 합니다 (예: custom attribute `custom:oid`에 매핑).
- 보조 수단으로 **정기 대조 배치**를 함께 둡니다: EventBridge Scheduler + Lambda가 Graph API에서 `accountEnabled=false`인 사용자를 조회해 Cognito에서 정리합니다.
- 이벤트 유실에 대비해 ②(이벤트 방식)와 정기 배치를 같이 운영하는 것을 권장합니다.

### ③ Pre Token Generation Lambda에서 상태 확인

선택 사항입니다.

- Pre Token Generation 트리거는 **Refresh Token으로 갱신할 때도 실행**됩니다.
- 여기서 Graph API로 `accountEnabled`를 확인하고, 비활성 계정이면 에러를 던져 토큰 갱신을 막을 수 있습니다.
- 다만 갱신할 때마다 Graph API를 호출하므로 지연과 호출 제한(throttling)을 고려해야 합니다. 캐싱(예: DynamoDB TTL)을 함께 쓰는 것이 좋습니다.

## 4. 주의: 이미 발급된 Access Token은 즉시 무효화되지 않음

`AdminUserGlobalSignOut`이나 토큰 폐기를 해도, Cognito가 거부하는 것은 **Cognito 자체 API 호출**뿐입니다. AgentCore Gateway의 `CUSTOM_JWT` authorizer나 API Gateway JWT authorizer는 **서명과** `exp`**만 로컬에서 검증**합니다 ([Cognito JWKS](https://vault.my-agentic-ai.click/?note=Project%2FAWSome+AI+Gateway%2FEntra+ID%2FCognito+JWKS.md) 참고). 그래서 이미 발급된 Access Token은 **만료될 때까지 통과합니다.**

→ 퇴사 처리 후 실제로 접근을 못 하게 될 때까지 걸리는 시간 ≈ **Access Token 유효기간**입니다. ①번처럼 Access Token을 짧게 두는 것이 중요한 이유입니다.

즉시 차단이 꼭 필요하면 Gateway에 별도의 **차단 목록(denylist, 예:** `sub` **또는** `origin_jti` **기준 DynamoDB 조회)** 검사를 추가해야 합니다.

## 5. 권장 구성 요약


| 단계  | 조치                                                                                        | 효과                 |
| --- | ----------------------------------------------------------------------------------------- | ------------------ |
| 기본  | Access Token 5\~15분, Refresh Token 짧게, rotation 켜기                                        | 노출 시간 최소화          |
| 자동화 | Graph change notification / SCIM → Lambda → `AdminUserGlobalSignOut` + `AdminDisableUser` | 퇴사 즉시 Refresh 차단   |
| 보조  | EventBridge Scheduler 정기 대조 배치                                                            | 이벤트 유실 대비          |
| 선택  | Pre Token Generation Lambda에서 `accountEnabled` 확인                                         | 갱신 시점마다 검증         |
| 선택  | Gateway denylist                                                                          | Access Token 즉시 차단 |


## 참고 문서

- [Amazon Cognito — Refresh tokens / Refresh token rotation](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-refresh-token.html)
- [Amazon Cognito — SAML sign-out](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-saml-idp-sign-out.html)
- [AdminDisableProviderForUser API](https://docs.aws.amazon.com/cognito-user-identity-pools/latest/APIReference/API_AdminDisableProviderForUser.html)
- [Using SAML identity providers with a user pool](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-saml-idp.html)
