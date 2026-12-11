package tftp

import (
	"os"
	"path/filepath"
	"strings"
)

// firmwareAliases maps boot-file names that server firmware hard-codes in its
// TFTP requests onto the files this service actually ships.
//
// Why this exists: part of the UEFI PXE population ignores the DHCP file field
// and asks for the UEFI "default removable media path"
// \EFI\BOOT\BOOTX64.EFI instead (older Lenovo System x, several Inspur and
// xFusion models), and legacy BIOS ROMs always ask for pxelinux.0. Those names
// do not match the deployed iPXE firmware, so the client dies with
// "PXE-T01 File not found". Matching is done on the base name only: the
// firmware is asking for "this architecture's boot program", not for a
// specific directory.
var firmwareAliases = map[string][]string{
	"bootx64.efi":     {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"boot.efi":        {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"grubx64.efi":     {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"shimx64.efi":     {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"snponly.efi":     {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"ipxe.efi":        {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"grub.efi":        {"ipxe.efi", "snponly.efi", "shimx64.efi", "grubx64.efi"},
	"bootia32.efi":    {"ipxe32.efi", "shimia32.efi", "grubia32.efi"},
	"grubia32.efi":    {"ipxe32.efi", "shimia32.efi", "grubia32.efi"},
	"bootaa64.efi":    {"snponly-arm64.efi", "shimaa64.efi", "grubaa64.efi"},
	"grubaa64.efi":    {"snponly-arm64.efi", "shimaa64.efi", "grubaa64.efi"},
	"pxelinux.0":      {"undionly.kpxe", "pxelinux.0"},
	"pxelinux.com":    {"undionly.kpxe", "pxelinux.0"},
	"undionly.kpxe":   {"undionly.kpxe", "pxelinux.0"},
	"netboot.xyz.efi": {"netboot.xyz.efi", "ipxe.efi", "snponly.efi"},
	"netboot.xyz.kpxe": {"netboot.xyz.kpxe", "undionly.kpxe"},
}

// looksLikeTraversal reports whether a request name is an escape attempt.
//
// A leading slash on its own is NOT an escape attempt: the UEFI default media
// path is \EFI\BOOT\BOOTX64.EFI and Lenovo/Inspur/xFusion firmware sends it
// verbatim, so it has to go through the alias table instead of being rejected
// as an attack. Drive letters, UNC prefixes and ".." components are.
func looksLikeTraversal(name string) bool {
	raw := strings.TrimSpace(strings.ReplaceAll(name, "\\", "/"))
	if raw == "" {
		return true
	}
	if len(raw) >= 2 && raw[1] == ':' {
		return true
	}
	if strings.HasPrefix(raw, "//") {
		return true
	}
	for _, part := range strings.Split(raw, "/") {
		if part == ".." {
			return true
		}
	}
	return false
}

// normalizeTFTPName lower-cases the request and drops any directory part, so
// \EFI\BOOT\BOOTX64.EFI, /bootx64.efi and BOOTX64.EFI all key the same alias.
func normalizeTFTPName(name string) string {
	raw := strings.ToLower(strings.TrimSpace(strings.ReplaceAll(name, "\\", "/")))
	raw = strings.TrimLeft(raw, "/")
	return filepath.Base(raw)
}

// aliasFile returns an existing boot file under root that can stand in for the
// requested name. It is only consulted after an exact match failed, and never
// for traversal attempts.
func aliasFile(root, name string) (string, bool) {
	if looksLikeTraversal(name) {
		return "", false
	}
	key := normalizeTFTPName(name)
	if key == "" || key == "." {
		return "", false
	}
	candidates := firmwareAliases[key]
	if len(candidates) == 0 {
		// Unknown name: fall back to a case-insensitive scan of the root,
		// because Linux treats IPXE.EFI and ipxe.efi as different files while
		// firmware does ask for the upper-case spelling of the same file.
		candidates = caseInsensitiveMatch(root, key)
	}
	tree, err := os.OpenRoot(root)
	if err != nil {
		return "", false
	}
	defer tree.Close()
	for _, candidate := range candidates {
		if !filepath.IsLocal(candidate) {
			continue
		}
		info, err := tree.Stat(candidate)
		if err != nil || !info.Mode().IsRegular() || info.Size() == 0 {
			continue
		}
		return candidate, true
	}
	return "", false
}

// caseInsensitiveMatch lists the root and returns entries whose name differs
// from key only in case. Only the top level is scanned: requests carrying a
// sub-directory go through the alias table, which keeps this cheap.
func caseInsensitiveMatch(root, key string) []string {
	entries, err := os.ReadDir(root)
	if err != nil {
		return nil
	}
	var out []string
	for _, entry := range entries {
		if entry.IsDir() {
			continue
		}
		if strings.EqualFold(entry.Name(), key) {
			out = append(out, entry.Name())
		}
	}
	return out
}
