# miniPC 관제·IoT·화면 운영

2026-11-08에 miniPC로 관제와 하드웨어 모니터 출력을 이전했다. Ubuntu Server 위에서 Xorg + Openbox + C/GTK 전용 앱을 실행하며 일반 데스크톱 전체나 브라우저를 띄우지 않는다.

2026-11-17에 기존 휴대폰 전용 Proton VPN exit 경로도 miniPC `miniserver`로 이전했다.
두 장비 모두 exit node를 유지하며, `eruinserver`는 일반 집 회선, `miniserver`는 휴대폰만 Proton VPN(모드 `vpn`) 또는 집 회선(모드 `direct`)을 사용한다. 전환은 [제어 페이지](../minipc-control/README.md).
VPN 중단 시 휴대폰 인터넷을 차단하며 miniPC 자체 서비스와 다른 기기의 경로는 기존대로 유지한다.
운영과 검증은 [phone-vpn/README.md](../phone-vpn/README.md)를 참조한다.

## 데이터와 화면 제어

- 본 서버: `minipc-telemetry-push.service`의 Rust 송신기가 서버 지표와 기존 메인 PC 수신 데이터를 제한된 SSH 명령으로 miniPC에 전달한다. 로컬 HTTP 상태를 병렬로 읽고, 사용자 서비스 상태는 systemd D-Bus 연결로 함께 조회한다.
- 저장장치: 본 서버의 `/srv/storage`와 `/`가 같은 파일시스템이면 `SYSTEM / DATA` 한 항목으로 전달한다. 용량을 합산하지 않으며 별도 디스크인 `BACKUP`은 따로 표시한다. 서로 다른 파일시스템이면 기존 개별 표시를 유지한다.
- miniPC: `minipc-hub.service`가 데이터를 모으고 온습도를 직접 읽으며, 서비스 상태를 감시하고 화면 제어 상태를 결정한다.
- miniPC 화면: 사용자 서비스 `minipc-kiosk.service`, `minipc-layout.service`, `minipc-power.service`. HDMI-2 연결과 1920×1200 물리 모드, 왼쪽 회전 후 1200×1920 표시를 확인했다.
- 서버 화면: `eruin-monitor-power.service`가 localhost:18088로 전달된 miniPC 정책을 읽어 기존 GNOME 화면·오디오 절전을 수행한다.
- 메인 PC 온라인이면 두 화면 모두 켜고, 보고가 끊겨 오프라인으로 판정되면 두 화면 모두 절전한다. 일반적으로 마지막 보고 뒤 약 15~30초가 걸린다.
- 서버 통신이 끊긴 것을 메인 PC 종료로 판단하지 않는다. 상태가 불명확하면 현재 화면 전원을 유지한다.
- 화면 전원 플러그는 제어하지 않는다. miniPC 모니터는 별도 전원을 유지하고 DPMS로 화면만 절전한다.

## 메인 PC의 직접 전송

직접 수신 주소는 `http://192.168.0.5:8088/api/v1/main-pc`다. 기존 메인 PC 에이전트의 주소에서 `.3`만 `.5`로 바꾸고 포트·경로·토큰은 유지하면 된다.
실제 메인 PC의 직접 보고 수신을 확인했으며 miniPC는 해당 보고를 우선 사용한다. 마지막 직접 보고는 비공개 체크포인트에 보관해 허브 재시작 때도 기존 서버의 오래된 오프라인 상태로 잘못 전환하지 않는다. 따라서 본 서버가 정지해도 메인 PC 상태 수신과 miniPC 화면 제어가 가능하다.
`.3:8088` 호환 수신 경로는 2026-12-06에 닫았다(메인 PC 직접 보고 확인 후). 방 온습도 센서는 hub만 읽는다.
일반 상태 API는 loopback 또는 인증된 요청만 허용하며, 에이전트 POST는 등록된 출발지와 기존 Bearer 토큰을 검증한다.

## IoT 자동화

실제 Tuya API는 miniPC 시스템 서비스 `iot-api.service`가 실행한다. 본 서버의 사용자 서비스 `minipc-tunnel.service`(2026-12-06 `iot-api.service`에서 이름 변경)는 SSH 터널이며 `127.0.0.1:8091`(IoT API)과 `127.0.0.1:18088`(hub)을 유지한다. 원본은 `main-server/`, 이전 유닛 백업은 `~/.local/state/unit-backup-20261206/`.
장치 설정 원본은 miniPC `~/.config/tuya-automation/devices.json`, API 토큰은 같은 디렉터리의 `api.token`이다. 파일은 소유자 전용이다. 토큰을 교체할 때는 호출하는 본 서버의 토큰도 함께 갱신한다.
기존 시간대별 조명 정책은 miniPC가 맡고, 천장등 확인창은 eruinserver의 기존 Ubuntu 화면에만 띄운다. 확인 결과에 따른 실제 스위치 명령은 miniPC의 API로 전달된다. 초기 이전·서비스 재시작 때 불필요하게 조명을 바꾸지 않도록 첫 온라인 동작은 생략하고 이후 실제 PC 상태 전환부터 적용한다.
본 서버의 watcher는 `TUYA_ENABLED=0`과 `CEILING_PROMPT_ENABLED=1`, miniPC watcher는 `CEILING_PROMPT_ENABLED=0`이다. 양쪽 watcher는 `MONITOR_CONNECTOR_ENABLED=0`이므로 중복 조명 제어나 Tuya 모니터 플러그 제어를 하지 않는다.

## 장애 감시

화면 아래에 감시 요약과 첫 경고를 표시한다. DNS 두 인스턴스, 웹사이트, 인증서 만료, Antigrid, IoT, KingoGPT, Hermes, GPU 음성, VTuber, 데이터 연결 및 루트 디스크 여유를 감시한다.
2026-12-06부터 `phone-vpn`(guard 활성, VPN 모드면 rule 1000/1001 존재·터널 정상·상태 180초 이내, direct 모드면 up)도 감시한다.
결과는 miniPC `state/health.sqlite3`에 30일 보관하며 변화는 journal에 남긴다. 외부 메신저·메일로 알림을 전송하지 않는다.
전환 시 관측 경고 1개는 본 서버 루트 디스크 여유 약 0.9GiB였다. 파일 정리 작업은 수행하지 않았다.

## 운영 명령

miniPC:

```bash
sudo systemctl status minipc-hub iot-api lightdm
systemctl --user status minipc-kiosk minipc-layout minipc-power
journalctl --user -u minipc-power -u minipc-layout
sudo journalctl -u minipc-hub
```

본 서버:

```bash
systemctl --user status minipc-telemetry-push minipc-tunnel eruin-monitor-power
curl -fsS http://127.0.0.1:18088/control/display
```

본 서버의 텔레메트리 송신기를 빌드하고 적용하려면 `minipc-ops`에서 실행한다.

```bash
cargo build --locked --release --manifest-path telemetry-push/Cargo.toml
install -Dm 755 telemetry-push/target/release/minipc-telemetry-push ~/.local/bin/minipc-telemetry-push
install -m 644 telemetry-push/minipc-telemetry-push.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user restart minipc-telemetry-push.service
```

## 검증과 복구

C/GTK 빌드·기존 자체검증·실행기 테스트, 기존 전원 루프 테스트 21개, 새 정책/실행 모드 테스트 17개를 통과했다. 실제 데이터로 1200×1920 GUI를 렌더링했고, 사용자가 HDMI 이전 후 화면을 확인했다.
서버 화면의 Mutter PowerSaveMode 3→0, miniPC의 DPMS Off→On을 약 2초간 실제 실행해 확인했다. Tuya 플러그와 PC 본체 전원은 변경하지 않았다. 실제 메인 PC 종료·부팅 시험은 이번에 강제로 수행하지 않았다.
이전 전 사용자 서비스와 watcher·C 소스는 본 서버 `/home/eruin/project/infra/migrations/20261108-minipc-phase2`에 보관했다. 복구할 때는 miniPC 조명 watcher와 본 서버의 정책 watcher를 함께 검토해 두 자동화가 장치를 동시에 제어하지 않도록 한다.

천장등 확인창을 eruinserver에서 실제 표시한 뒤 자동 취소해 위치를 확인했다. 해당 검증에서는 장치 명령을 보내지 않았다.

## 하단 miniPC 요약 화면

하단의 ACPI·코어별 온도 등 중복 센서 표시는 제거했다. 서버 CPU 온도는 상단 카드에만 표시하고 저장장치는 사용량과 NVMe Composite 온도 한 개를 표시한다.
miniPC CPU·RAM·패키지 온도·루트 디스크·송수신 속도·가동 시간을 5초마다 로컬에서 수집한다. CPU와 네트워크는 누적 카운터 차이로 계산하며 첫 표본과 카운터 초기화 시에는 수치를 숨긴다.
서버 카드도 실제 보고 시점을 기준으로 `Online · Ns ago`를 표시한다. GPU 모델명·전력 제한 문구는 표시하지 않으며 실제 GPU 전력은 유지한다.
