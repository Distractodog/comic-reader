/* Native launcher for Dokusha.app.
 *
 * Prefers LIVE src/ and venv so code edits show on the next launch:
 *   1) Adjacent repo (<repo>/Dokusha.app) — normal local-dev layout
 *   2) Path in Contents/Resources/live-repo.txt — used by copies in /Applications
 * Falls back to the bundled copy under Contents/Resources/app if neither works.
 */
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void parent_directory(const char *path, char *out, size_t out_size) {
    strncpy(out, path, out_size - 1);
    out[out_size - 1] = '\0';
    char *slash = strrchr(out, '/');
    if (slash != NULL) {
        *slash = '\0';
    }
}

static int resolve_executable_path(char *exe_path, size_t size) {
    uint32_t buf_size = (uint32_t)size;
    if (_NSGetExecutablePath(exe_path, &buf_size) != 0) {
        return -1;
    }

    char resolved[PATH_MAX];
    if (realpath(exe_path, resolved)) {
        strncpy(exe_path, resolved, size - 1);
        exe_path[size - 1] = '\0';
    }
    return 0;
}

/* Run Python with the given working dir, source root and site-packages.
 * Returns only on failure; on success it replaces this process via execv. */
static int run(const char *python, const char *cwd, const char *src_dir,
               const char *main_py, const char *site_packages, int live) {
    char pythonpath[2 * PATH_MAX];

    if (chdir(cwd) != 0) {
        perror("chdir");
        return 1;
    }

    snprintf(pythonpath, sizeof(pythonpath), "%s:%s", src_dir, site_packages);
    setenv("COVER_LAUNCHED_FROM_APP", "1", 1);
    setenv("COVER_BUNDLED_LAUNCH", live ? "0" : "1", 1);
    setenv("PYTHONPATH", pythonpath, 1);
    setenv("DYLD_LIBRARY_PATH", "/opt/homebrew/opt/expat/lib", 1);

    char *const new_argv[] = {(char *)python, (char *)main_py, NULL};
    execv(python, new_argv);
    perror("exec python");
    return 1;
}

static int launch(const char *boot_path) {
    char macos_dir[PATH_MAX];
    char bundle_python[PATH_MAX];

    parent_directory(boot_path, macos_dir, sizeof(macos_dir));
    snprintf(bundle_python, sizeof(bundle_python), "%s/Dokusha", macos_dir);

    if (access(bundle_python, X_OK) != 0) {
        fprintf(stderr, "Dokusha: bundled runtime not found at %s\n", bundle_python);
        return 1;
    }

    /* Prefer LIVE source when available:
     * 1) Adjacent repo: .app lives at <repo>/Dokusha.app (three levels up
     *    from Contents/MacOS) — normal local-dev layout.
     * 2) Path recorded in Contents/Resources/live-repo.txt — used when a real
     *    copy of the .app is installed somewhere else (e.g. /Applications). */
    char repo_candidates[2][PATH_MAX];
    int n_candidates = 0;

    char repo_unresolved[PATH_MAX];
    snprintf(repo_unresolved, sizeof(repo_unresolved), "%s/../../..", macos_dir);
    if (realpath(repo_unresolved, repo_candidates[n_candidates])) {
        n_candidates++;
    }

    char marker_unresolved[PATH_MAX];
    char marker_path[PATH_MAX];
    snprintf(marker_unresolved, sizeof(marker_unresolved),
             "%s/../Resources/live-repo.txt", macos_dir);
    if (realpath(marker_unresolved, marker_path)) {
        FILE *fp = fopen(marker_path, "r");
        if (fp) {
            char line[PATH_MAX];
            if (fgets(line, sizeof(line), fp)) {
                size_t len = strlen(line);
                while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r')) {
                    line[--len] = '\0';
                }
                if (len > 0 && realpath(line, repo_candidates[n_candidates])) {
                    n_candidates++;
                }
            }
            fclose(fp);
        }
    }

    for (int i = 0; i < n_candidates; i++) {
        char live_src[PATH_MAX];
        char live_main[PATH_MAX];
        char live_sp[PATH_MAX];
        snprintf(live_src, sizeof(live_src), "%s/src", repo_candidates[i]);
        snprintf(live_main, sizeof(live_main), "%s/src/main.py", repo_candidates[i]);
        snprintf(live_sp, sizeof(live_sp),
                 "%s/venv/lib/python3.12/site-packages", repo_candidates[i]);

        if (access(live_main, R_OK) == 0 && access(live_sp, R_OK) == 0) {
            return run(bundle_python, repo_candidates[i], live_src, live_main,
                       live_sp, 1);
        }
    }

    /* Fallback: bundled snapshot under Contents/Resources/app. */
    char app_unresolved[PATH_MAX];
    char app_root[PATH_MAX];
    snprintf(app_unresolved, sizeof(app_unresolved), "%s/../Resources/app", macos_dir);
    if (!realpath(app_unresolved, app_root)) {
        fprintf(stderr, "Dokusha: app files missing (live or bundled). Run scripts/setup_macos_app.sh\n");
        return 1;
    }

    char bundled_main[PATH_MAX];
    char bundled_src[PATH_MAX];
    char bundled_sp[PATH_MAX];
    snprintf(bundled_src, sizeof(bundled_src), "%s/src", app_root);
    snprintf(bundled_main, sizeof(bundled_main), "%s/src/main.py", app_root);
    snprintf(bundled_sp, sizeof(bundled_sp), "%s/site-packages", app_root);

    if (access(bundled_main, R_OK) != 0) {
        fprintf(stderr, "Dokusha: main.py not found at %s\n", bundled_main);
        return 1;
    }
    if (access(bundled_sp, R_OK) != 0) {
        fprintf(stderr, "Dokusha: bundled packages not found at %s\n", bundled_sp);
        return 1;
    }

    return run(bundle_python, app_root, bundled_src, bundled_main, bundled_sp, 0);
}

int main(int argc, char **argv) {
    char boot_path[PATH_MAX];
    (void)argc;

    if (argv[0] && realpath(argv[0], boot_path)) {
        /* argv[0] is reliable when launched from a shell. */
    } else if (resolve_executable_path(boot_path, sizeof(boot_path)) != 0) {
        perror("executable path");
        return 1;
    }

    return launch(boot_path);
}
