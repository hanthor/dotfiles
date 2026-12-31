// Populate the sidebar
//
// This is a script, and not included directly in the page, to control the total size of the book.
// The TOC contains an entry for each page, so if each page includes a copy of the TOC,
// the total size of the page becomes O(n**2).
class MDBookSidebarScrollbox extends HTMLElement {
    constructor() {
        super();
    }
    connectedCallback() {
        this.innerHTML = '<ol class="chapter"><li class="chapter-item expanded affix "><a href="index.html">Introduction</a></li><li class="chapter-item expanded affix "><li class="part-title">Core Concepts</li><li class="chapter-item expanded "><a href="architecture.html">Architecture</a></li><li class="chapter-item expanded "><a href="units.html">Units</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="ansible-migration.html">What replaced Ansible</a></li></ol></li><li class="chapter-item expanded "><a href="tailnet.html">Tailnet hygiene</a></li><li class="chapter-item expanded "><a href="inventory.html">Inventory &amp; Groups</a></li><li class="chapter-item expanded "><a href="bitwarden.html">Secrets with Bitwarden</a></li><li class="chapter-item expanded "><a href="onboarding.html">Onboarding a New Machine</a></li><li class="chapter-item expanded "><a href="qr-onboarding.html">QR Secret Onboarding</a></li><li class="chapter-item expanded "><a href="runbook.html">Operational Runbook</a></li><li class="chapter-item expanded "><a href="operational-readiness.html">Operational Readiness</a></li><li class="chapter-item expanded "><a href="automation.html">Bots, Agents &amp; Guardrails</a></li><li class="chapter-item expanded "><a href="scripts.html">Utility Scripts</a></li><li class="chapter-item expanded affix "><li class="part-title">Fleet Reference</li><li class="chapter-item expanded "><a href="fleet.html">Fleet status</a></li><li class="chapter-item expanded "><a href="network.html">Network</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="network/gateway/index.html">Gateway</a></li><li class="chapter-item "><a href="network/kvm/index.html">KVM</a></li></ol></li><li class="chapter-item expanded "><div>Desktops</div><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="desktop/dilli/index.html">Dilli</a></li><li class="chapter-item "><a href="desktop/himachal/index.html">Himachal</a></li><li class="chapter-item "><a href="desktop/kanpur/index.html">Kanpur</a></li><li class="chapter-item "><a href="desktop/kerala/index.html">Kerala</a></li></ol></li><li class="chapter-item expanded "><div>Servers</div><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="servers/bihar.html">Bihar</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="servers/stalwart-upgrade.html">Upgrade Stalwart</a></li><li class="chapter-item "><a href="servers/stalwart-client-ip.html">Stalwart client IPs and auto-ban</a></li><li class="chapter-item "><a href="servers/stalwart-backup.html">Stalwart backup and restore</a></li><li class="chapter-item "><a href="servers/stalwart-admin-hardening.html">Stalwart administrator hardening</a></li><li class="chapter-item "><a href="servers/stalwart-token-policy.html">Stalwart token policy</a></li><li class="chapter-item "><a href="servers/stalwart-brand.html">Stalwart brand</a></li><li class="chapter-item "><a href="servers/stalwart-passkeys.html">Stalwart passkeys</a></li><li class="chapter-item "><a href="servers/bihar-sso.html">Single sign-on for the other services</a></li></ol></li><li class="chapter-item "><a href="servers/karnataka.html">Karnataka</a></li><li class="chapter-item "><a href="servers/home-k3s.html">Home k3s cluster</a></li><li class="chapter-item "><a href="servers/stalwart-dcr.html">Stalwart: open client registration</a></li><li class="chapter-item "><a href="servers/stalwart-mail.html">Stalwart: mail for reilly.asia</a></li><li class="chapter-item "><a href="servers/stalwart-dav.html">Stalwart: calendars and contacts</a></li><li class="chapter-item "><a href="servers/identity-monitoring.html">Identity monitoring (Stalwart)</a></li><li class="chapter-item "><a href="servers/identity-break-glass.html">Identity break-glass</a></li><li class="chapter-item "><a href="servers/hives.html">Hives hosting &amp; failover (off)</a></li><li class="chapter-item "><a href="servers/spindle-vps/index.html">Spindle VPS (matrix.reilly.asia)</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="servers/spindle-vps/upgrade-to-main.html">Upgrade to main (draft)</a></li><li class="chapter-item "><a href="servers/spindle-vps/incident-2026-11-17-media.html">2026-11 media and sync incident</a></li></ol></li><li class="chapter-item "><a href="servers/punjab/index.html">Punjab (retired)</a></li><li class="chapter-item "><a href="servers/goa/index.html">Goa</a></li><li class="chapter-item "><a href="servers/home-k8s-images.html">Home Kubernetes Images (not deployed)</a></li></ol></li><li class="chapter-item expanded "><li class="part-title">TunaOS Infrastructure</li><li class="chapter-item expanded "><a href="servers/aws/index.html">TunaOS AWS Account &amp; IaC</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="cluster/hive.html">Hive Agent Fleet (off)</a></li></ol></li><li class="chapter-item expanded "><li class="part-title">Roles Reference</li><li class="chapter-item expanded "><a href="roles/sshd.html">sshd</a></li><li class="chapter-item expanded "><a href="roles/sudo.html">sudo</a></li><li class="chapter-item expanded "><a href="roles/apk_packages.html">apk_packages</a></li><li class="chapter-item expanded "><a href="roles/server_hardening.html">server_hardening</a></li><li class="chapter-item expanded "><a href="roles/fleet_facts.html">fleet_facts &amp; osquery</a></li><li class="chapter-item expanded "><a href="roles/retired_services.html">retired_services</a></li><li class="chapter-item expanded "><a href="roles/homebrew.html">homebrew</a></li><li class="chapter-item expanded "><a href="roles/flatpak.html">flatpak</a></li><li class="chapter-item expanded "><a href="roles/termux_packages.html">termux_packages</a></li><li class="chapter-item expanded "><a href="roles/shell_fonts.html">shell_fonts (unit)</a></li><li class="chapter-item expanded "><a href="roles/shell_dotfiles.html">shell_dotfiles (chezmoi)</a></li><li class="chapter-item expanded "><a href="roles/shell_atuin.html">shell_atuin (chezmoi + unit)</a></li><li class="chapter-item expanded "><a href="roles/shell_ai.html">shell_ai (unit)</a></li><li class="chapter-item expanded "><a href="roles/omp.html">omp (unit)</a></li><li class="chapter-item expanded "><a href="roles/local-llm.html">local-llm (unit)</a></li><li class="chapter-item expanded "><a href="roles/git.html">git (chezmoi)</a></li><li class="chapter-item expanded "><a href="roles/neovim.html">neovim (chezmoi)</a></li><li class="chapter-item expanded "><a href="roles/bitwarden.html">bitwarden</a></li><li class="chapter-item expanded "><a href="roles/ssh_keys.html">ssh_keys</a></li><li class="chapter-item expanded "><a href="roles/ssh_mesh.html">ssh_mesh</a></li><li class="chapter-item expanded "><a href="roles/github.html">github (unit)</a></li><li class="chapter-item expanded "><a href="roles/tailscale.html">tailscale</a></li><li class="chapter-item expanded "><a href="roles/kube.html">kube (unit)</a></li><li class="chapter-item expanded "><a href="roles/forgejo_registry.html">forgejo_registry (unit)</a></li><li class="chapter-item expanded "><a href="roles/gnome.html">gnome</a></li><li class="chapter-item expanded "><a href="roles/zen_browser.html">zen_browser</a></li><li class="chapter-item expanded "><a href="roles/browser_fxa.html">browser_fxa</a></li><li class="chapter-item expanded "><a href="roles/bluefin_common.html">bluefin_common</a></li><li class="chapter-item expanded "><a href="roles/pipewire_audio.html">pipewire_audio</a></li><li class="chapter-item expanded "><a href="roles/syncthing.html">syncthing</a></li><li class="chapter-item expanded "><a href="roles/systemd.html">systemd</a></li><li class="chapter-item expanded "><a href="roles/proxy.html">proxy (Caddy)</a></li><li class="chapter-item expanded "><a href="roles/tailscale_cert.html">tailscale_cert</a></li><li class="chapter-item expanded "><a href="roles/bst_dashboard.html">bst_dashboard</a></li><li class="chapter-item expanded "><a href="roles/appflowy.html">appflowy</a></li><li class="chapter-item expanded "><a href="roles/authentik.html">authentik</a></li><li class="chapter-item expanded "><a href="roles/n8n.html">n8n</a></li><li class="chapter-item expanded affix "><li class="part-title">Archive</li><li class="chapter-item expanded "><a href="archive/talos-k8s.html">Home Talos cluster (replaced by k3s)</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="archive/talos-home-cluster/cluster.html">Cluster handbook</a></li><li class="chapter-item "><a href="archive/talos-home-cluster/bihar/index.html">Bihar on Talos</a></li><li class="chapter-item "><a href="archive/talos-home-cluster/karnataka/index.html">Karnataka on Talos</a></li></ol></li><li class="chapter-item expanded "><a href="servers/aws-k8s/cluster.html">AWS Talos cluster (terminated 2026-10-25)</a><a class="toggle"><div>❱</div></a></li><li><ol class="section"><li class="chapter-item "><a href="servers/aws-k8s/shutdown-2026-10-25.html">Shutdown, 2026-10-25</a></li></ol></li><li class="chapter-item expanded "><a href="archive/vps/matrix/index.html">Matrix VPS (retired)</a></li><li class="chapter-item expanded "><a href="archive/vps/telengana/index.html">Telengana VPS (retired)</a></li></ol>';
        // Set the current, active page, and reveal it if it's hidden
        let current_page = document.location.href.toString().split("#")[0];
        if (current_page.endsWith("/")) {
            current_page += "index.html";
        }
        var links = Array.prototype.slice.call(this.querySelectorAll("a"));
        var l = links.length;
        for (var i = 0; i < l; ++i) {
            var link = links[i];
            var href = link.getAttribute("href");
            if (href && !href.startsWith("#") && !/^(?:[a-z+]+:)?\/\//.test(href)) {
                link.href = path_to_root + href;
            }
            // The "index" page is supposed to alias the first chapter in the book.
            if (link.href === current_page || (i === 0 && path_to_root === "" && current_page.endsWith("/index.html"))) {
                link.classList.add("active");
                var parent = link.parentElement;
                if (parent && parent.classList.contains("chapter-item")) {
                    parent.classList.add("expanded");
                }
                while (parent) {
                    if (parent.tagName === "LI" && parent.previousElementSibling) {
                        if (parent.previousElementSibling.classList.contains("chapter-item")) {
                            parent.previousElementSibling.classList.add("expanded");
                        }
                    }
                    parent = parent.parentElement;
                }
            }
        }
        // Track and set sidebar scroll position
        this.addEventListener('click', function(e) {
            if (e.target.tagName === 'A') {
                sessionStorage.setItem('sidebar-scroll', this.scrollTop);
            }
        }, { passive: true });
        var sidebarScrollTop = sessionStorage.getItem('sidebar-scroll');
        sessionStorage.removeItem('sidebar-scroll');
        if (sidebarScrollTop) {
            // preserve sidebar scroll position when navigating via links within sidebar
            this.scrollTop = sidebarScrollTop;
        } else {
            // scroll sidebar to current active section when navigating via "next/previous chapter" buttons
            var activeSection = document.querySelector('#sidebar .active');
            if (activeSection) {
                activeSection.scrollIntoView({ block: 'center' });
            }
        }
        // Toggle buttons
        var sidebarAnchorToggles = document.querySelectorAll('#sidebar a.toggle');
        function toggleSection(ev) {
            ev.currentTarget.parentElement.classList.toggle('expanded');
        }
        Array.from(sidebarAnchorToggles).forEach(function (el) {
            el.addEventListener('click', toggleSection);
        });
    }
}
window.customElements.define("mdbook-sidebar-scrollbox", MDBookSidebarScrollbox);
