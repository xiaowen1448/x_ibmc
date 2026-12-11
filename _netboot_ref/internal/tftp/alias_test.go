package tftp

import (
	"os"
	"path/filepath"
	"testing"
)

// 固件硬编码引导文件名的兼容性回归。
//
// 一部分 UEFI PXE 实现不理会 DHCP 下发的 file 字段，而是按 UEFI 规范的
// "可移动媒体默认路径" \EFI\BOOT\BOOTX64.EFI 去取文件；传统 BIOS ROM 固定找
// pxelinux.0。这些名字与部署的 iPXE 固件不一致，必须能映射过去。

func TestAliasResolvesHardCodedFirmwareNames(t *testing.T) {
	root := t.TempDir()
	for _, name := range []string{"ipxe.efi", "undionly.kpxe", "snponly.efi"} {
		if err := os.WriteFile(filepath.Join(root, name), []byte(name), 0644); err != nil {
			t.Fatal(err)
		}
	}
	cases := map[string]string{
		`\EFI\BOOT\BOOTX64.EFI`: "ipxe.efi",
		"BOOTX64.EFI":           "ipxe.efi",
		"/bootx64.efi":          "ipxe.efi",
		"grubx64.efi":           "ipxe.efi",
		"pxelinux.0":            "undionly.kpxe",
		"PXELINUX.0":            "undionly.kpxe",
	}
	for request, want := range cases {
		got, ok := aliasFile(root, request)
		if !ok {
			t.Fatalf("aliasFile(%q) found nothing, want %q", request, want)
		}
		if got != want {
			t.Fatalf("aliasFile(%q) = %q, want %q", request, got, want)
		}
	}
}

func TestAliasResolvesCaseInsensitively(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "ipxe.efi"), []byte("ipxe"), 0644); err != nil {
		t.Fatal(err)
	}
	got, ok := aliasFile(root, "IPXE.EFI")
	if !ok || got != "ipxe.efi" {
		t.Fatalf("aliasFile(IPXE.EFI) = %q, %v; want ipxe.efi", got, ok)
	}
}

func TestAliasRejectsTraversalAndUnknownNames(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "ipxe.efi"), []byte("ipxe"), 0644); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"../../etc/passwd", "..", `C:\bootx64.efi`, `\\server\share\ipxe.efi`, "menu.ipxe", ""} {
		if got, ok := aliasFile(root, name); ok {
			t.Fatalf("aliasFile(%q) must not resolve, got %q", name, got)
		}
	}
}

func TestLooksLikeTraversalAllowsUEFIDefaultPath(t *testing.T) {
	if looksLikeTraversal(`\EFI\BOOT\BOOTX64.EFI`) {
		t.Fatal("UEFI default media path must not count as traversal")
	}
	if !looksLikeTraversal("../ipxe.efi") {
		t.Fatal("parent directory escape must count as traversal")
	}
	if !looksLikeTraversal(`C:\ipxe.efi`) {
		t.Fatal("drive letter must count as traversal")
	}
}
