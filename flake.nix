{
  description = "Kinocut — guardrailed local video editing MCP server and kino CLI with ffmpeg bundled";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-24.11";
  };

  outputs = { self, nixpkgs }:
    let
      pyproject = builtins.fromTOML (builtins.readFile ./pyproject.toml);
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in {
      packages = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          py = pkgs.python3Packages;
          kinocut = py.buildPythonApplication {
            pname = pyproject.project.name;
            version = pyproject.project.version;
            pyproject = true;
            src = self;

            build-system = [ py.hatchling ];

            nativeBuildInputs = [ pkgs.makeWrapper ];

            dependencies = with py; [
              anyio
              httpx
              mcp
              numpy
              pillow
              pydantic
              pyyaml
              rich
            ];

            makeWrapperArgs = [
              "--prefix" "PATH" ":" (pkgs.lib.makeBinPath [ pkgs.ffmpeg ])
            ];

            doCheck = false;

            meta = with pkgs.lib; {
              description = "Guardrailed local video editing MCP server, Python client, and kino CLI";
              homepage = "https://kinocut.dev/";
              license = licenses.asl20;
              mainProgram = "kino";
              platforms = systems;
            };
          };
        in {
          default = kinocut;
          inherit kinocut;
        });

      apps = forAllSystems (system: {
        default = {
          type = "app";
          program = "${self.packages.${system}.default}/bin/kino";
        };
      });
    };
}
