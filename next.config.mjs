/** @type {import('next').NextConfig} */
const nextConfig = {
	agentRules: false,
	async rewrites() {
		return [
			{
				source: "/api/:path*",
				destination: `${(process.env.ECHOAI_BACKEND_ORIGIN || "http://127.0.0.1:8000").replace(/\/$/, "")}/api/:path*`,
			},
		];
	},
};

export default nextConfig;
