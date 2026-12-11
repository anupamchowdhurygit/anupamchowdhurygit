{ pkgs, ... }: {
  channel = "stable-24.05";
  packages = [
    pkgs.python311
    pkgs.python311Packages.pip
    pkgs.chromium
    pkgs.libreoffice
  ];
  idx = {
    extensions = [
      "ms-python.python"
    ];
    previews = {
      enable = true;
      previews = {
        web = {
          command = ["streamlit" "run" "dashboard.py" "--server.port" "$PORT" "--server.address" "0.0.0.0"];
          manager = "web";
        };
      };
    };
  };
}
