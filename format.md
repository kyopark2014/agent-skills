# Azure Entra-ID

## 사전 준비

- AWS Console의 Cognito에서 Domain 정보를 아래와 같이 확인합니다.

![image](img_1fb1293f770140569b8904480eaed6b9.png)

- Cognito에서 Entra-ID를 federation하기 위해 필요한 정보는 Application(Client) ID, Client Secret, Directory(Tenant) ID 입니다.

## Entra ID 설정

- [Microsoft Entra 관리 센터 (https://entra.microsoft.com/)](https://entra.microsoft.com/)에 접속합니다.

![image](img_c4e6addff2854c4e9c69995cc03f2274.png)

- 상단의 앱 등록에서 \[새 등록\]을 선택합니다.

![image](img_dd05d167ff7a4e96a864b346f342401c.png)

- 애플리케이션 등록에서 이름을 입력합니다. 여기서는 **A-GW**로 입력하였습니다. 이후 지원되는 계정 유형은 단일 테넌트를 선택합니다.

![image](img_9f35b1fa3ddf48c7badcfaa14e02956c.png)



- 리디렉션 URI에서 **웹**을 선택하고, Redirection URI를 입력합니다.

```bash
https://<COGNITO_DOMAIN>.auth.<REGION>.amazoncognito.com/oauth2/idpresponse
```



![image](img_9e89441fdbb34c24804010b66a9ada1c.png)

- **등록** 버튼을 누르면 아래와 같이 Application ID를 확인할 수 있습니다.

Directory (tenent) ID와 Application (client) ID를 복사합니다.

![image](img_18d6eede864a4e5380bc6d110fdf8861.png)

- 기본 정보에서 \[인증서 또는 비밀 추가\]를 클릭하여 아래처럼 **새 클라이언트 암호**를 선택합니다.

![image](img_c37005e99ec54cd985d88da4e6ea4cab.png)

- 설명을 입력하고 추가를 누릅니다.

![image](img_7af5726cbaf9430e82106c135809f78d.png)

- 아래의 암호의 값을 복사합니다.

![image](img_699693fd4d73485c9c245b30f21bc59b.png)

이와같이 Application(Client) ID, Client Secret, Directory(Tenant) ID을 모두 준비하였습니다.

- 선택적 클레임

그룹정보 수신을 위해 추가합니다. **토큰 구성**을 선택한 후에 **선택적 클레임 추가**를 선택합니다.

![image](img_b09c6234e7ce4ae3b33e197794d1950d.png)

아래와 같이 선택적 클레임 추가에서 **ID**와 **email**을 선택하고 추가 버튼을 누릅니다.

![image](img_a2710ccb2b4e4392b5f0fc30a90e1f8e.png)

다시 **그룹 클레임 추가**를 연 뒤 **애플리케이션에 할당된 그룹**을 선택합니다.

![그룹 클레임 — 애플리케이션에 할당된 그룹](img_5869f41d648f4278b7f2fc458d0910e0.png)

**유형별 토큰 속성 사용자 지정**의 **ID**에서 **sAMAccountName**을 고르고, **그룹을 역할 클레임으로 내보내기**를 켭니다. 이 옵션이 있어야 Entra가 그룹을 `roles` claim으로 내보내고, Cognito attribute mapping이 `roles` → `custom:entra_groups`로 받을 수 있습니다.

![그룹을 역할 클레임으로 내보내기](img_40b1de2e9d534e8d921822d5e8332a75.png)

설정을 마치면 **추가**를 누릅니다.

이제 **추가** 버튼을 선택합니다.

왼쪽 메뉴의 **매니페스트**를 선택합니다.

![image](img_43264f3150494e59b87d7d7961c818ee.png)

\*\*Microsoft Graph 앱 매니페스트(신규)\*\*에서 아래와 같이 **groupMembershipClaims**의 값을 ApplicationGroup에서 **SecurityGroup**로 바꾼후에 저장합니다.

![image](img_873067172cf042e2af0fb11e3951a2e0.png)

## Group 권한 추가

앱 등록에서 \[A-GW\]를 선택한 후에 API 사용권한에서 Microsoft Graph를 선택합니다.

![image](img_c454896811744a789bd54937615137d1.png)

권한중에 Group.Read.All을 아래와 같이 추가합니다.

![image](img_eb1b505064f745caae195cf47358709a.png)

Group.Read.All 추가후에 아래 그림처럼 해당 항목에 관리자 허용이 되지 않았다면 그림처럼 관리자 동의 허용을 선택합니다.

![image](img_f9c323b1795247cd84a69bda4deb071c.png)

아래와 같은 팝업이 나오면 \[예\]를 선택합니다.

![image](img_45b376f8c8344fb8b2d61830cee33e73.png)
