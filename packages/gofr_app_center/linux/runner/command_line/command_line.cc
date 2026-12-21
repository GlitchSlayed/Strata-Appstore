#include "command_line.h"

#include <stdio.h>
#include <string.h>

static const char* executable_name(const char* path) {
  const char* slash = strrchr(path, '/');
  if (slash != NULL) {
    return slash + 1;
  }
  return path;
}

static bool is_help_requested(int argc, char** argv) {
  for (int i = 1; i < argc; ++i) {
    if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
      return true;
    }
  }
  return false;
}

bool handle_command_line(int argc, char** argv, int* exit_status) {
  if (!is_help_requested(argc, argv)) return false;

  const char* name = executable_name(argv[0]);
  static const char help[] =
      "Usage: %s [--search QUERY] [--installed | --updates | --packages] [--read-only]\n"
      "Strata Software: manage apps, system packages, Flatpak runtimes and DNF repositories.\n"
      "Nothing changes until you confirm a plan. Use --read-only for browsing only.\n";
  const int written = fprintf(stdout, help, name);
  if (written < 0 || fflush(stdout) != 0) {
    *exit_status = 1;
  } else {
    *exit_status = 0;
  }
  return true;
}
