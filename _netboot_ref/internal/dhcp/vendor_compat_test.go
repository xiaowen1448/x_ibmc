package dhcp

import (
	"context"
	"testing"

	"pxe/internal/observability"
	"pxe/internal/storage"
)

// 多厂商服务器（联想 / 浪潮 / 超聚变）固件识别的兼容性回归。
//
// 现场事实：只认 Option 93 时，一部分只在 Option 60 的 vendor class 里带
// Arch 字段的 UEFI 栈会被误判成 BIOS，拿到 undionly.kpxe 后直接卡死；
// 认不出的 arch 码（RISC-V / 龙芯等）也不能按 BIOS 处理——新机型几乎都是
// UEFI-only。

func TestArchFromVendorClassWhenOption93Missing(t *testing.T) {
	cases := []struct {
		name       string
		option93   []byte
		vendor     string
		wantArch   string
		wantOption string
	}{
		{"lenovo uefi", []byte{0, 7}, "PXEClient:Arch:00007:UNDI:003001", "uefi_x64", "ipxe-x86_64.efi"},
		{"inspur bios", []byte{0, 0}, "PXEClient:Arch:00000:UNDI:002001", "bios", "undionly.kpxe"},
		{"vendor class only uefi", nil, "PXEClient:Arch:00007:UNDI:003001", "uefi_x64", "ipxe-x86_64.efi"},
		{"vendor class only bios", nil, "PXEClient:Arch:00000:UNDI:002001", "bios", "undionly.kpxe"},
		{"vendor class short arch", nil, "PXEClient:Arch:7:UNDI:002001", "uefi_x64", "ipxe-x86_64.efi"},
		{"option 93 wins over vendor class", []byte{0, 0}, "PXEClient:Arch:00007:UNDI:003001", "bios", "undionly.kpxe"},
		{"unknown arch falls back to uefi", []byte{0, 99}, "PXEClient", "uefi_x64", "ipxe-x86_64.efi"},
		{"no arch info at all", nil, "PXEClient", "uefi_x64", "ipxe-x86_64.efi"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			ctx := context.Background()
			store, settings := testStoreAndSettings(t, ctx)
			settings.DHCP.Mode = "dhcp"
			settings.DHCP.PoolStart = "192.168.1.200"
			settings.DHCP.PoolEnd = "192.168.1.200"
			settings.DHCP.Router = "192.168.1.1"
			settings.DHCP.DNS = []string{"192.168.1.1"}
			settings.BootFiles.UEFIX64 = "ipxe-x86_64.efi"
			settings.BootFiles.BIOS = "undionly.kpxe"

			extra := []testOption{testOpt(60, []byte(tc.vendor))}
			if tc.option93 != nil {
				extra = append(extra, testOpt(93, tc.option93))
			}
			req := testPXEPacket(1, extra...)
			resp := buildResponse(ctx, settings, store, observability.NewHub(nil), req, false)
			if len(resp) < 240 {
				t.Fatalf("expected an offer, got %d bytes", len(resp))
			}
			if got := bootFileName(resp); got != tc.wantOption {
				t.Fatalf("boot file = %q, want %q", got, tc.wantOption)
			}
			if got := archName(tc.option93, tc.vendor); got != tc.wantArch {
				t.Fatalf("archName = %q, want %q", got, tc.wantArch)
			}
		})
	}
}

func TestPXEDetectionWithoutVendorClass(t *testing.T) {
	// 只带 Option 93 或 Option 94（RFC 4578 客户端标识）的固件也是 PXE 客户端
	if !isPXEClient(map[byte][]byte{93: {0, 7}}, "", false) {
		t.Fatal("client with option 93 must be treated as PXE")
	}
	if !isPXEClient(map[byte][]byte{94: {1, 0, 0}}, "", false) {
		t.Fatal("client with option 94 must be treated as PXE")
	}
	// 大小写变体
	if !isPXEClient(map[byte][]byte{60: []byte("PXECLIENT:Arch:00007")}, "PXECLIENT:Arch:00007", false) {
		t.Fatal("upper-case vendor class must be treated as PXE")
	}
	// 普通客户端（手机/电脑）仍然不是 PXE
	if isPXEClient(map[byte][]byte{55: {1, 3, 6}}, "MSFT 5.0", false) {
		t.Fatal("plain DHCP client must not be treated as PXE")
	}
}

func TestOption43IsConfigurableAndOffByDefault(t *testing.T) {
	ctx := context.Background()
	store, settings := testStoreAndSettings(t, ctx)
	settings.DHCP.Mode = "dhcp"
	settings.DHCP.PoolStart = "192.168.1.200"
	settings.DHCP.PoolEnd = "192.168.1.200"
	settings.DHCP.Router = "192.168.1.1"
	settings.DHCP.DNS = []string{"192.168.1.1"}
	req := testPXEPacket(1, testOpt(60, []byte("PXEClient")), testOpt(93, []byte{0, 7}))

	// 默认（含空值）不发 Option 43：dnsmasq 的 proxy-DHCP 行为，也是唯一在
	// 联想 ThinkSystem UEFI PXE 栈上验证可用的组合。
	for _, mode := range []string{"", "off"} {
		settings.DHCP.Option43 = mode
		resp := buildResponse(ctx, settings, store, observability.NewHub(nil), req, false)
		if got := parseOptions(resp[240:])[43]; len(got) != 0 {
			t.Fatalf("option43=%q must not be advertised, got %x", mode, got)
		}
	}
	// 老固件确实需要时可以显式打开
	settings.DHCP.Option43 = "mtftp"
	resp := buildResponse(ctx, settings, store, observability.NewHub(nil), req, false)
	if got := parseOptions(resp[240:])[43]; len(got) == 0 {
		t.Fatal("option43=mtftp must be advertised")
	}
	settings.DHCP.Option43 = "discovery"
	resp = buildResponse(ctx, settings, store, observability.NewHub(nil), req, false)
	if got := parseOptions(resp[240:])[43]; len(got) == 0 {
		t.Fatal("option43=discovery must be advertised")
	}
	// 未知值按 off 处理
	settings.DHCP.Option43 = "bogus"
	resp = buildResponse(ctx, settings, store, observability.NewHub(nil), req, false)
	if got := parseOptions(resp[240:])[43]; len(got) != 0 {
		t.Fatalf("unknown option43 must be ignored, got %x", got)
	}
}

func TestValidateSettingsRejectsUnknownOption43(t *testing.T) {
	ctx := context.Background()
	store, _ := testStoreAndSettings(t, ctx)
	settings := store.DefaultSettings()
	settings.DHCP.Option43 = "nope"
	if err := storage.ValidateSettings(settings); err == nil {
		t.Fatal("expected unknown option43 to be rejected")
	}
	settings.DHCP.Option43 = "off"
	if err := storage.ValidateSettings(settings); err != nil {
		t.Fatalf("option43=off must be accepted: %v", err)
	}
}

func bootFileName(resp []byte) string {
	if len(resp) < 236 {
		return ""
	}
	for i := 108; i < 236; i++ {
		if resp[i] == 0 {
			return string(resp[108:i])
		}
	}
	return string(resp[108:236])
}
